// Thin JSON client for the Memory Butler engine's Core API (docs/CORE_API.md).
// Pure logic: no host imports, so unit tests exercise decoding/classification
// directly and register.tsx only supplies the process runner.

export type CoreJsonObject = Record<string, unknown>

export type EngineRunnerOutcome = {
  ok: boolean
  skipped?: boolean
  message: string
  output: string
  exitCode?: number
  stdoutTruncated?: boolean
  failure?: 'python_missing' | 'spawn_failed' | 'timeout' | 'error'
}

export type EngineRunner = (
  args: string[],
  timeoutMs: number,
  stdin?: string,
) => Promise<EngineRunnerOutcome>

export type CoreFailureReason =
  | 'unsupported'
  | 'python_missing'
  | 'timeout'
  | 'spawn_failed'
  | 'invalid_json'
  | 'stdout_truncated'
  | 'skipped'
  | 'exit_error'

export type CoreReply =
  | { ok: true; data: CoreJsonObject }
  | {
      ok: false
      reason: CoreFailureReason
      message: string
      data: CoreJsonObject | null
    }

export type DecodeOptions = {
  /** Accept 0.9.x search/verify payloads that predate api_version. */
  allowLegacy?: boolean
  /** Text sent to the engine's standard input (manual --text-stdin). */
  stdin?: string
}

export const CORE_API_VERSION = 1

function isRecord(value: unknown): value is CoreJsonObject {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function asString(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

export function decodeCoreOutcome(
  outcome: EngineRunnerOutcome,
  options: DecodeOptions = {},
): CoreReply {
  if (outcome.stdoutTruncated) {
    return {
      ok: false,
      reason: 'stdout_truncated',
      message: '引擎输出被截断，无法解析 JSON',
      data: null,
    }
  }
  const text = (outcome.output || '').trim()
  if (!text) {
    if (outcome.failure === 'python_missing') {
      return {
        ok: false,
        reason: 'python_missing',
        message: outcome.message || '找不到 Python',
        data: null,
      }
    }
    if (
      outcome.failure === 'timeout' ||
      /timeout|timed out|超时/i.test(outcome.message || '')
    ) {
      return {
        ok: false,
        reason: 'timeout',
        message: outcome.message || '引擎超时',
        data: null,
      }
    }
    if (outcome.failure === 'spawn_failed') {
      return {
        ok: false,
        reason: 'spawn_failed',
        message: outcome.message || '引擎启动失败',
        data: null,
      }
    }
    if (outcome.skipped) {
      return {
        ok: false,
        reason: 'skipped',
        message: outcome.message || '已跳过',
        data: null,
      }
    }
    return {
      ok: false,
      reason: outcome.ok ? 'invalid_json' : 'exit_error',
      message: outcome.message || '引擎没有返回 JSON',
      data: null,
    }
  }

  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch {
    if (outcome.skipped) {
      return {
        ok: false,
        reason: 'skipped',
        message: outcome.message || '已跳过',
        data: null,
      }
    }
    return {
      ok: false,
      reason: 'invalid_json',
      message: outcome.message || '引擎输出无法解析为 JSON',
      data: null,
    }
  }
  if (!isRecord(parsed)) {
    return {
      ok: false,
      reason: 'invalid_json',
      message: '引擎输出不是 JSON 对象',
      data: null,
    }
  }

  const version = parsed.api_version
  if (version === undefined) {
    if (!options.allowLegacy) {
      return {
        ok: false,
        reason: 'unsupported',
        message: '引擎响应缺少 api_version',
        data: parsed,
      }
    }
  } else if (version !== CORE_API_VERSION) {
    return {
      ok: false,
      reason: 'unsupported',
      message: `不支持的 api_version：${String(version)}`,
      data: parsed,
    }
  }

  if (parsed.ok === true) return { ok: true, data: parsed }
  const message =
    asString(parsed.error) ||
    outcome.message ||
    `引擎退出码 ${String(outcome.exitCode ?? '?')}`
  if (parsed.skipped === true || outcome.skipped) {
    return { ok: false, reason: 'skipped', message, data: parsed }
  }
  return { ok: false, reason: 'exit_error', message, data: parsed }
}

export async function callCore(
  runner: EngineRunner,
  args: string[],
  timeoutMs: number,
  options: DecodeOptions = {},
): Promise<CoreReply> {
  let outcome: EngineRunnerOutcome
  try {
    outcome = await runner(args, timeoutMs, options.stdin)
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error)
    return {
      ok: false,
      reason: /timeout|timed out|超时/i.test(message) ? 'timeout' : 'spawn_failed',
      message,
      data: null,
    }
  }
  return decodeCoreOutcome(outcome, options)
}

// ------------------------------------------------------------ argument builders

export function resolveArgs(options: {
  sessionId?: string
  cwd?: string
  prompt?: string
  mode?: 'panel' | 'capture'
}): string[] {
  const args = ['resolve', '--json', '--mode', options.mode || 'panel']
  if (options.sessionId) args.push('--session', options.sessionId)
  if (options.cwd) args.push('--cwd', options.cwd)
  if (options.prompt) args.push('--prompt', options.prompt)
  return args
}

export function renderHandoffArgs(project: string, limit = 8_000): string[] {
  return [
    'render-handoff',
    '--json',
    '--project',
    project,
    '--limit',
    String(limit),
  ]
}

export function searchArgs(query: string, limit = 60): string[] {
  return ['search', '--json', '--query', query, '--limit', String(limit)]
}

export function verifyArgs(options: {
  project: string
  sessionId?: string
  cwd?: string
}): string[] {
  const args = ['verify', '--json', '--quiet', '--project', options.project]
  if (options.sessionId) args.push('--session', options.sessionId)
  if (options.cwd) args.push('--cwd', options.cwd)
  return args
}

export function snapshotArgs(options: {
  sessionId?: string
  cwd?: string
  project?: string
  includeHidden?: boolean
  /** Keep absolute local file paths for the trusted panel; exports default to relative. */
  localPaths?: boolean
}): string[] {
  const args = ['snapshot', '--json']
  if (options.sessionId) args.push('--session', options.sessionId)
  if (options.cwd) args.push('--cwd', options.cwd)
  if (options.project) args.push('--project', options.project)
  if (options.includeHidden) args.push('--include-hidden')
  if (options.localPaths) args.push('--local-paths')
  return args
}

export function captureArgs(options: {
  sessionId: string
  project?: string
  cwd?: string
  transcript?: string
  event?: string
  force?: boolean
}): string[] {
  const args = ['capture', '--json', '--session', options.sessionId]
  if (options.project) args.push('--project', options.project)
  if (options.cwd) args.push('--cwd', options.cwd)
  if (options.transcript) args.push('--transcript', options.transcript)
  if (options.event) args.push('--event', options.event)
  if (options.force) args.push('--force')
  return args
}

export function manualArgs(options: {
  project: string
  action: 'show' | 'set' | 'append' | 'clear'
  redacted?: boolean
}): string[] {
  const args = ['manual', '--json', '--project', options.project]
  if (options.action === 'show') {
    args.push('--show')
  } else if (options.action === 'clear') {
    args.push('--clear')
  } else {
    args.push(options.action === 'set' ? '--set' : '--append', '--text-stdin')
  }
  if (options.redacted) args.push('--redacted')
  return args
}

// ------------------------------------------------------------ response readers

export type CoreMatch = {
  kind: string
  project: string
  path: string
  missingName: string
}

export function readCoreMatch(data: CoreJsonObject): CoreMatch {
  const raw = isRecord(data.match) ? data.match : {}
  return {
    kind: asString(raw.kind),
    project: asString(raw.project),
    path: asString(raw.path),
    missingName: asString(raw.missing_name),
  }
}

export type CorePromptHit = {
  project: string
  tier: string
  keyword: string
  matched: string
  length: number
}

export function readCorePrompt(data: CoreJsonObject): {
  kind: string
  hits: CorePromptHit[]
} {
  const raw = isRecord(data.prompt) ? data.prompt : {}
  const hits: CorePromptHit[] = []
  const list = Array.isArray(raw.hits) ? raw.hits : []
  for (const item of list) {
    if (!isRecord(item)) continue
    hits.push({
      project: asString(item.project),
      tier: asString(item.tier),
      keyword: asString(item.keyword),
      matched: asString(item.matched),
      length: typeof item.length === 'number' ? item.length : 0,
    })
  }
  return { kind: asString(raw.kind) || 'none', hits }
}

export function readCoreWarnings(data: CoreJsonObject): string[] {
  const list = Array.isArray(data.warnings) ? data.warnings : []
  return list.filter((item): item is string => typeof item === 'string')
}

export type CoreSnapshotProject = {
  name: string
  aliases: string[]
  sessions: number
  lastActive: string
  path: string
}

export type CoreSnapshotData = {
  status: string
  hasIndex: boolean
  indexOk: boolean
  brokenProjects: string[]
  projects: CoreSnapshotProject[]
  linksOk: boolean
  match: CoreMatch
  project: {
    name: string
    path: string
    lastCaptureAt: string
    state: CoreJsonObject | null
    stateError: string
  } | null
  warnings: string[]
}

export function readCoreSnapshot(data: CoreJsonObject): CoreSnapshotData | null {
  const status = asString(data.status)
  if (!status) return null
  const index = isRecord(data.index) ? data.index : {}
  const links = isRecord(data.links) ? data.links : {}
  const projects: CoreSnapshotProject[] = []
  const rawProjects = Array.isArray(data.projects) ? data.projects : []
  for (const item of rawProjects) {
    if (!isRecord(item)) continue
    const name = asString(item.name)
    if (!name) continue
    const aliases = Array.isArray(item.aliases)
      ? item.aliases.filter(
          (alias): alias is string => typeof alias === 'string' && Boolean(alias),
        )
      : []
    projects.push({
      name,
      aliases,
      sessions: typeof item.sessions === 'number' ? item.sessions : 0,
      lastActive: asString(item.last_active),
      path: asString(item.path) || `projects/${name}`,
    })
  }
  let project: CoreSnapshotData['project'] = null
  if (isRecord(data.project)) {
    const name = asString(data.project.name)
    if (name) {
      const meta = isRecord(data.project.meta) ? data.project.meta : {}
      project = {
        name,
        path: asString(data.project.path),
        lastCaptureAt: asString(meta.last_capture_at),
        state: isRecord(data.project.state) ? data.project.state : null,
        stateError: asString(data.project.state_error),
      }
    }
  }
  const brokenProjects = Array.isArray(index.broken_projects)
    ? index.broken_projects.filter(
        (item): item is string => typeof item === 'string' && Boolean(item),
      )
    : []
  return {
    status,
    hasIndex: index.exists === true,
    indexOk: index.ok === true,
    brokenProjects,
    projects,
    linksOk: links.ok !== false,
    match: readCoreMatch(data),
    project,
    warnings: readCoreWarnings(data),
  }
}

export type CoreManualData = {
  project: string
  action: string
  manual: string
  isDefault: boolean
  redacted: boolean
  changed: boolean
  path: string
  warnings: string[]
}

export function readCoreManual(data: CoreJsonObject): CoreManualData {
  return {
    project: asString(data.project),
    action: asString(data.action),
    manual: asString(data.manual),
    isDefault: data.is_default === true,
    redacted: data.redacted === true,
    changed: data.changed === true,
    path: asString(data.path),
    warnings: readCoreWarnings(data),
  }
}

export type CoreCaptureData = {
  ok: boolean
  skipped: boolean
  status: string
  reason: string
  errorCode: string
  error: string
  project: string
  path: string
  sessionId: string
  sessions: number
  humanTurns: number
  updatedAt: string
  warnings: string[]
}

export function readCoreCapture(data: CoreJsonObject): CoreCaptureData {
  return {
    ok: data.ok === true,
    skipped: data.skipped === true,
    status: asString(data.status),
    reason: asString(data.reason),
    errorCode: asString(data.error_code),
    error: asString(data.error),
    project: asString(data.project),
    path: asString(data.path),
    sessionId: asString(data.session_id),
    sessions: typeof data.sessions === 'number' ? data.sessions : 0,
    humanTurns: typeof data.human_turns === 'number' ? data.human_turns : 0,
    updatedAt: asString(data.updated_at),
    warnings: readCoreWarnings(data),
  }
}
