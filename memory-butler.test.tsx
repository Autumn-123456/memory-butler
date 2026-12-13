import type { EngineInterface, On } from 'claude-code'
import { expect, mock, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'

const PANE = {
  plugin: 'memory-butler',
  component: 'Pane',
  requestId: 'memory-butler',
  props: {
    title: '记忆管家',
    isFocused: false,
    bodyColumns: 60,
    placement: 'dock',
    scroll: { offset: 0, bodyRows: 24 },
    view: {},
  },
} as const

const ROOT = 'D:/memory-butler-test/data'
const INDEX = `${ROOT}/index.json`
const LINKS = `${ROOT}/links.json`
const PROJECT_DIR = `${ROOT}/projects/示例项目`
const PROJECT = `${PROJECT_DIR}/project.json`
const STATE = `${PROJECT_DIR}/state.json`
const BRIEF = `${PROJECT_DIR}/brief.md`
const CWD = 'D:/memory-butler-test/work'
const SID = 'sid-current'

const INDEX_DOC = JSON.stringify({
  version: 1,
  updated_at: '2026-12-11T11:00:00Z',
  projects: [
    {
      name: '示例项目',
      aliases: ['示例'],
      sessions: 2,
      last_active: '2026-12-11T11:00:00Z',
      path: 'projects/示例项目',
    },
  ],
})

const PROJECT_DOC = JSON.stringify({
  name: '示例项目',
  aliases: ['示例'],
  session_ids: ['sid-current', 'sid-other'],
  groups: [{ workspace: 'D:/demo/示例项目', sessions: 2 }],
  updated_at: '2026-12-11T11:00:00Z',
})

const STATE_DOC = JSON.stringify({
  goal: '做一个能接续记忆的示例面板',
  current_work: '正在接记忆数据',
  next_step: '补测试和文档',
  pending_text: '',
  concepts: '',
  errors: '',
  todos: ['写测试', '补文档', '跑安装验收'],
  decisions: [
    {
      at: '2026-12-10T10:00:00Z',
      session: 'sid-other',
      question: '先做面板还是先接数据？',
      answer: '先接数据',
    },
  ],
  files: [
    {
      path: 'D:\\demo\\示例项目\\src\\main.py',
      edits: 79,
      sessions: 2,
    },
    // The same file captured with another slash style and drive case: the pane
    // must fold these into one row, not list it twice.
    {
      path: 'd:/demo/示例项目/src/main.py',
      edits: 20,
      sessions: 1,
    },
    {
      path: 'D:\\demo\\示例项目\\src\\view.py',
      edits: 33,
      sessions: 1,
    },
    {
      path: 'D:\\demo\\示例项目\\config.json',
      edits: 8,
      sessions: 1,
    },
    {
      path: 'D:\\demo\\示例项目\\README.md',
      edits: 5,
      sessions: 2,
    },
    {
      path: 'D:\\demo\\示例项目\\assets\\logo.png',
      edits: 3,
      sessions: 1,
    },
    {
      path: 'D:\\demo\\示例项目\\src\\render.py',
      edits: 1,
      sessions: 1,
    },
  ],
  sessions: [
    {
      session_id: 'sid-current',
      title: '示例会话一',
      last_at: '2026-12-11T10:00:00Z',
      human_turns: 8,
    },
    {
      session_id: 'sid-other',
      title: '示例会话二',
      last_at: '2026-12-10T10:00:00Z',
      human_turns: 23,
    },
  ],
  updated_at: '2026-12-11T11:00:00Z',
})

type Served = {
  files: Map<string, string>
  writes: Array<{ path: string; text: string; ifVersion?: number }>
}

/** The engine hands a hook `e.path` with the platform's own separators. */
function pathKey(path: string): string {
  return path.replace(/\\/g, '/')
}

/**
 * Serves a fixed file table to the plugin and records its writes. A write that
 * stands at a version lands in the table too, as the host's would.
 */
function serve(on: On, files: Record<string, string>): Served {
  const store = new Map(Object.entries(files))
  const writes: Served['writes'] = []

  on('fs.exists', (_, e) => ({ value: store.has(pathKey(e.path)) }))
  on('fs.read', (_, e) => {
    const text = store.get(pathKey(e.path))
    if (text === undefined) throw new Error(`no such file: ${e.path}`)
    return { value: text }
  })
  on('fs.stat', (_, e) => ({
    value: {
      kind: 'file',
      size: (store.get(pathKey(e.path)) ?? '').length,
      mtimeMs: 0,
      isLink: false,
      version: 1,
    },
  }))
  on('fs.write', (_, e) => {
    const path = pathKey(e.path)
    writes.push({ path, text: e.text, ifVersion: e.ifVersion })
    if (e.ifVersion !== undefined && e.ifVersion > 0 && !store.has(path)) {
      return { value: { isSet: false, version: 0 } }
    }
    if (e.ifVersion === 0 && store.has(path)) {
      return { value: { isSet: false, version: 1 } }
    }
    store.set(path, e.text)
    return { value: { isSet: true, version: 1 } }
  })

  return { files: store, writes }
}

function session(
  on: On,
  cwd = CWD,
  id = SID,
  onOpen?: (
    pane: { id: string; title?: string },
    $: EngineInterface,
  ) => void | Promise<void>,
): void {
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('command.register', () => ({ value: { command: 'mem' } }))
  on('ui.open', async ($, e) => {
    await onOpen?.(e, $)
    return { value: { isPlaced: true } }
  })
  on('session.id', () => ({ value: id }))
  on('session.cwd', () => ({ value: cwd }))
  on('session.root', () => ({ value: cwd }))
  on('process.hookEnv', () => ({ value: { CLAUDE_PLUGIN_DATA: ROOT } }))
}

async function start($: Engine): Promise<void> {
  await $.session.start({ cwd: CWD, surface: 'vscode', isInteractive: true })
}

/**
 * Answers every host command as a successful no-op and records its argv.
 * With `skipWord`, that subcommand exits 2 (the engine's "[跳过]") instead.
 */
function processMock(on: On, calls: string[][], skipWord = ''): void {
  on('process.run', (_, e) => {
    calls.push([...e.argv])
    const skipped = Boolean(skipWord) && e.argv.includes(skipWord)
    return {
      value: {
        exitCode: skipped ? 2 : 0,
        stdout: skipped ? '[跳过] 另一个捕获正在进行，请稍后重试。' : '',
        stderr: '',
        isStdoutTruncated: false,
        isStderrTruncated: false,
      },
    }
  })
}

/** Answers the debug log line the injection path writes. */
function logMock(on: On): void {
  on('ui.log', () => ({ value: undefined }))
}

test('status reads the project state and opens the pane', async ($, on) => {
  let opened: { id: string; title?: string } | undefined
  session(on, CWD, SID, pane => {
    opened = pane
  })
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })

  await start($)
  const ran = await $.command.run({ command: 'mem' })

  expect(ran?.text).toContain('记忆管家 · 示例项目')
  expect(ran?.text).toContain('待办 3 项')
  expect(ran?.text).toContain('会话 2 个')
  expect(opened?.id).toBe('memory-butler')
  expect(opened?.title).toContain('示例项目')
})

test('the pane shows goal, todos, decisions and the current session', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })

  await start($)
  await $.command.run({ command: 'mem' })

  for (const surface of ['terminal', 'desktop', 'vscode'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })

    expect((await ui.find({ type: 'Text', text: /记忆管家/ }))?.text).toBe('记忆管家')
    const linkedBadge = await ui.find({
      type: 'Text',
      text: /已接进「示例项目」/,
    })
    expect(linkedBadge?.props.color, 'linked badge is green').toBe('success')
    expect(await ui.find({ type: 'Text', text: /做一个能接续记忆的示例面板/ })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /写测试/ })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /先做面板还是先接数据/ })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /← 当前/ })).toBeTruthy()
    await ui.unmount()
  }
})

test('the pane switches projects, searches and confirms a link', async ($, on) => {
  session(on)
  const secondProject = '记忆管家'
  const secondDir = `${ROOT}/projects/${secondProject}`
  const index = JSON.stringify({
    version: 1,
    projects: [
      {
        name: '示例项目',
        aliases: ['示例'],
        sessions: 2,
        path: 'projects/示例项目',
      },
      { name: secondProject, aliases: [], sessions: 1, path: `projects/${secondProject}` },
    ],
  })
  const secondState = JSON.stringify({
    goal: '记忆管家自己的目标',
    sessions: [],
    updated_at: '2026-12-11T11:00:00Z',
  })
  serve(on, {
    [INDEX]: index,
    [PROJECT]: PROJECT_DOC,
    [STATE]: STATE_DOC,
    [`${secondDir}/project.json`]: JSON.stringify({
      name: secondProject,
      aliases: [],
      session_ids: [],
      groups: [],
    }),
    [`${secondDir}/state.json`]: secondState,
  })
  const calls: string[][] = []
  processMock(on, calls)

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  expect(await ui.find({ key: 'panel-refresh' })).toBeTruthy()
  expect(await ui.find({ key: 'panel-search' })).toBeTruthy()
  // Already linked: no misleading "关联到这里" for the current project.
  expect(await ui.find({ key: 'panel-link' })).toBeUndefined()
  expect(
    await ui.find({ type: 'Text', text: /新会话会自动接续/ }),
  ).toBeTruthy()

  await ui.select({ key: 'panel-project', value: secondProject })
  expect(await ui.find({ type: 'Text', text: /记忆管家自己的目标/ })).toBeTruthy()
  expect(await ui.find({ key: 'panel-link' })).toBeTruthy()

  await ui.input({ key: 'panel-search', text: '示例' })
  expect(await ui.find({ type: 'Text', text: /搜索「示例」/ })).toBeTruthy()

  await ui.press({ key: 'panel-link' })
  expect(await ui.find({ type: 'Text', text: /再点一次/ })).toBeTruthy()
  await ui.press({ key: 'panel-confirm-yes' })

  const move = calls.find(argv => argv.includes('move'))
  expect(move?.join(' ')).toContain('--project 记忆管家')
  await ui.unmount()
})

test('the pane shows full state text without ellipses', async ($, on) => {
  session(on)
  const longGoal =
    '把项目接续做稳。' + '这段目标故意写得很长，用来确认面板不会截断。'.repeat(20) +
    '目标结尾标记'
  const state = JSON.stringify({
    goal: longGoal,
    current_work: '当前进展也完整显示，结尾标记 CONT-END。',
    next_step: '下一步完整显示，结尾标记 NEXT-END。',
    todos: ['待办一', '待办二', '待办三', '第四条待办 TAG-TODO-4'],
    decisions: [
      { question: '问题一', answer: '回答一' },
      { question: '问题二', answer: '回答二' },
      { question: '第三条决策 TAG-DECISION-3', answer: '第三条回答' },
    ],
    sessions: [
      { session_id: 's1', title: '会话一', last_at: '2026-12-11T10:00:00Z', human_turns: 1 },
      { session_id: 's2', title: '会话二', last_at: '2026-12-11T09:00:00Z', human_turns: 2 },
      { session_id: 's3', title: '会话三', last_at: '2026-12-11T08:00:00Z', human_turns: 3 },
      { session_id: 's4', title: '第四条会话 TAG-SESSION-4', last_at: '2026-12-11T07:00:00Z', human_turns: 4 },
    ],
    updated_at: '2026-12-11T11:00:00Z',
  })
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: state })

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  expect((await ui.find({ type: 'Text', text: /目标结尾标记/ }))?.text).toBe(longGoal)
  expect(await ui.find({ type: 'Text', text: /CONT-END/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /NEXT-END/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /TAG-TODO-4/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /TAG-DECISION-3/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /TAG-SESSION-4/ })).toBeTruthy()
  await ui.unmount()
})

test('the pane renders work notes as a document and colours paths and commands', async ($, on) => {
  session(on)
  const state = JSON.stringify({
    goal: '修好 D:\\demo\\记忆管家\\hooks\\register.tsx，然后 /mem doctor',
    current_work: [
      '## 本轮进展',
      '- **重点**：改 `scripts/memory_engine.py`',
      '1. 跑测试',
      '- 改动 D:\\work\\demo\\app.tsx（20 次编辑）',
      '| 项 | 值 |',
      '|---|---|',
      '| 颜色 | ide |',
    ].join('\n'),
    todos: [],
    decisions: [],
    sessions: [],
    updated_at: '2026-12-11T11:00:00Z',
  })
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: state })

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  expect(await ui.find({ type: 'Text', text: /##/ }), 'raw heading marks').toBeUndefined()
  expect(await ui.find({ type: 'Text', text: /\*\*/ }), 'raw bold marks').toBeUndefined()
  expect(
    await ui.find({ type: 'Text', text: /\|\s*-{3}/ }),
    'raw table separator',
  ).toBeUndefined()

  const heading = await ui.find({ type: 'Text', text: '本轮进展' })
  expect(heading?.props.bold, 'heading is bold').toBe(true)

  const paths = await ui.findAll({ type: 'Text', text: /register\.tsx/ })
  expect(paths.some(node => node.props.color === 'ide'), 'path is ide').toBe(true)
  const codePaths = await ui.findAll({ type: 'Text', text: /memory_engine\.py/ })
  expect(
    codePaths.some(node => node.props.color === 'ide'),
    'code path is ide',
  ).toBe(true)
  const parenPaths = await ui.findAll({ type: 'Text', text: /app\.tsx/ })
  expect(
    parenPaths.some(node => node.text === 'D:\\work\\demo\\app.tsx'),
    'path stops before a full-width bracket',
  ).toBe(true)
  const commands = await ui.findAll({ type: 'Text', text: /\/mem doctor/ })
  expect(
    commands.some(node => node.props.color === 'claude'),
    'command is claude',
  ).toBe(true)

  expect(await ui.find({ type: 'Text', text: /颜色/ }), 'table row').toBeTruthy()
  await ui.unmount()
})

test('the pane folds long progress and todos, and opens them in place', async ($, on) => {
  session(on)
  const work = Array.from({ length: 12 }, (_, index) => `进展第${index + 1}行`).join('\n')
  const todos = Array.from({ length: 7 }, (_, index) => `待办第${index + 1}条`)
  const state = JSON.stringify({
    goal: '分页目标',
    current_work: work,
    todos,
    decisions: [],
    sessions: [],
    updated_at: '2026-12-11T11:00:00Z',
  })
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: state })

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  expect(await ui.find({ type: 'Text', text: /进展第6行/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /进展第7行/ })).toBeUndefined()
  expect(await ui.find({ key: 'panel-expand-work' })).toBeTruthy()
  await ui.press({ key: 'panel-expand-work' })
  expect(await ui.find({ type: 'Text', text: /进展第7行/ })).toBeTruthy()

  expect(await ui.find({ type: 'Text', text: /待办第5条/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /待办第6条/ })).toBeUndefined()
  expect(await ui.find({ key: 'panel-expand-todos' })).toBeTruthy()
  await ui.press({ key: 'panel-expand-todos' })
  expect(await ui.find({ type: 'Text', text: /待办第6条/ })).toBeTruthy()

  await ui.unmount()
})

test('no index says where it looked', async ($, on) => {
  session(on)
  serve(on, {})

  await start($)
  const ran = await $.command.run({ command: 'mem' })

  expect(ran?.text).toContain('未找到记忆数据')
  expect(ran?.text).toContain(INDEX)
})

test('no match lists the projects to link', async ($, on) => {
  session(on, 'D:/demo/别的目录', 'sid-unknown')
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })

  await start($)
  const ran = await $.command.run({ command: 'mem' })

  expect(ran?.text).toContain('记忆管家')

  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })
  expect(await ui.find({ type: 'Text', text: /未匹配到项目/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /未接进项目/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /示例项目/ })).toBeTruthy()
  await ui.unmount()
})

test('a broad workspace does not claim every session under it', async ($, on) => {
  session(on, 'C:/Users/Public/Documents/其他项目', 'sid-unknown')
  const broad = JSON.stringify({
    projects: [
      {
        name: '示例项目',
        aliases: ['示例'],
        path: 'projects/示例项目',
      },
    ],
  })
  const broadProject = JSON.stringify({
    name: '示例项目',
    session_ids: [],
    groups: [{ workspace: 'C:\\Users\\Public' }, { workspace: 'D:\\demo' }],
  })
  serve(on, {
    [INDEX]: broad,
    [PROJECT]: broadProject,
    [STATE]: STATE_DOC,
  })

  await start($)
  await $.command.run({ command: 'mem' })

  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })
  expect(await ui.find({ type: 'Text', text: /未匹配到项目/ })).toBeTruthy()
  await ui.unmount()
})

test('a removed session is not matched by its old workspace', async ($, on) => {
  session(on, 'D:/memory-butler-test/work', SID)
  const index = JSON.stringify({
    projects: [{ name: '记忆管家', aliases: [], path: 'projects/记忆管家' }],
  })
  const project = JSON.stringify({
    name: '记忆管家',
    aliases: [],
    session_ids: [],
    groups: [{ workspace: 'D:/memory-butler-test/work' }],
    updated_at: '2026-12-11T11:00:00Z',
  })
  serve(on, {
    [INDEX]: index,
    [`${ROOT}/projects/记忆管家/project.json`]: project,
    [`${ROOT}/projects/记忆管家/state.json`]: STATE_DOC,
    [`${ROOT}/projects/记忆管家/removed/${SID}.json`]: '{}',
  })

  await start($)
  const ran = await $.command.run({ command: 'mem' })

  expect(ran?.text).toContain('未匹配到项目')
})

test('link lets the engine move the session and never writes links itself', async ($, on) => {
  session(on, 'D:/demo/别的目录', 'sid-unknown')
  const served = serve(on, {
    [INDEX]: INDEX_DOC,
    [PROJECT]: PROJECT_DOC,
    [STATE]: STATE_DOC,
  })
  const calls: string[][] = []
  processMock(on, calls)

  await start($)
  const ran = await $.command.run({ command: 'mem', args: 'link 示例项目' })

  expect(ran?.text).toContain('已把当前会话关联到「示例项目」')
  expect(served.writes).toHaveLength(0)

  const move = calls.find(argv => argv.includes('move'))
  expect(move).toBeTruthy()
  expect(move).toContain('--project')
  expect(move).toContain('示例项目')

  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })
  expect(await ui.find({ type: 'Text', text: /示例项目/ })).toBeTruthy()
  await ui.unmount()
})

test('remove asks the engine to take the session out', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processMock(on, calls)

  await start($)
  const ran = await $.command.run({ command: 'mem', args: 'remove' })

  expect(ran?.text).toContain('已把当前会话移出项目记忆')
  const remove = calls.find(argv => argv.includes('remove'))
  expect(remove).toBeTruthy()
  expect(remove).toContain('--session')
  expect(remove).toContain(SID)
})

test('restore passes an optional project name to the engine', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processMock(on, calls)

  await start($)
  const ran = await $.command.run({ command: 'mem', args: 'restore 示例项目' })

  expect(ran?.text).toContain('已把当前会话放回项目记忆')
  const restore = calls.find(argv => argv.includes('restore'))
  expect(restore).toBeTruthy()
  expect(restore).toContain('--project')
  expect(restore).toContain('示例项目')
})

test('link refuses an ambiguous name and writes nothing', async ($, on) => {
  session(on)
  const two = JSON.stringify({
    projects: [
      { name: '演示项目一', aliases: ['演示项目'], path: 'projects/演示项目一' },
      { name: '演示项目二', aliases: ['演示项目'], path: 'projects/演示项目二' },
    ],
  })
  const served = serve(on, { [INDEX]: two })

  await start($)
  const ran = await $.command.run({ command: 'mem', args: 'link 演示项目' })

  expect(ran?.text).toContain('匹配到多个项目')
  expect(served.writes).toHaveLength(0)
})

test('link reports the engine refusing a broken links.json without touching it', async ($, on) => {
  session(on)
  const served = serve(on, {
    [INDEX]: INDEX_DOC,
    [PROJECT]: PROJECT_DOC,
    [STATE]: STATE_DOC,
    [LINKS]: '{not json',
  })
  on('process.run', (_, e) => {
    if (e.argv.includes('--version')) {
      return {
        value: {
          exitCode: 0,
          stdout: 'Python 3.12',
          stderr: '',
          isStdoutTruncated: false,
          isStderrTruncated: false,
        },
      }
    }
    return {
      value: {
        exitCode: 1,
        stdout: '[失败] links.json 不是 JSON 对象，未改动任何文件。\n',
        stderr: '',
        isStdoutTruncated: false,
        isStderrTruncated: false,
      },
    }
  })

  await start($)
  await $.command.run({ command: 'mem' })
  const ran = await $.command.run({ command: 'mem', args: 'link 示例项目' })

  expect(ran?.text).toContain('links.json 不是 JSON 对象')
  expect(served.writes).toHaveLength(0)

  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })
  expect(await ui.find({ type: 'Text', text: /links.json 解析失败/ })).toBeTruthy()
  await ui.unmount()
})

test('search finds state, decisions and brief text', async ($, on) => {
  session(on, 'D:/demo/别的目录', 'sid-unknown')
  serve(on, {
    [INDEX]: INDEX_DOC,
    [PROJECT]: PROJECT_DOC,
    [STATE]: STATE_DOC,
    [BRIEF]: '# 示例项目\n\n示例使用渲染模型。',
  })

  await start($)
  const ran = await $.command.run({ command: 'mem', args: 'search 示例' })

  expect(ran?.text).toContain('搜索「示例」')
  expect(ran?.text).toContain('项目 1')

  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })
  expect(await ui.find({ type: 'Text', text: /搜索「示例」/ })).toBeTruthy()
  expect(
    await ui.find({ type: 'Text', text: /会话｜示例会话二/ }),
  ).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /搜索模式/ })).toBeTruthy()
  await ui.unmount()
})

test('search with no keyword prints usage', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })

  await start($)
  const ran = await $.command.run({ command: 'mem', args: 'search' })

  expect(ran?.text).toContain('/mem')
  expect(ran?.text).toContain('search')
})

test('refresh reads again and says so', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })

  await start($)
  await $.command.run({ command: 'mem' })
  const ran = await $.command.run({ command: 'mem', args: 'refresh' })

  expect(ran?.text).toContain('记忆数据已重读')
  expect(ran?.text).toContain('1 个项目')
  expect(ran?.text).toContain('示例项目')
})

test('an unknown subcommand prints usage and leaves the pane alone', async ($, on) => {
  let opened = 0
  session(on, CWD, SID, () => {
    opened += 1
  })
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })

  await start($)
  const ran = await $.command.run({ command: 'mem', args: 'nope' })

  expect(ran?.text).toContain('/mem')
  expect(opened).toBe(0)
})

test('the pane renders before any status call', async ($, on) => {
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })
  expect((await ui.find({ type: 'Text', text: /记忆管家/ }))?.text).toBe('记忆管家')
  expect(await ui.find({ type: 'Text', text: /运行 \/mem/ })).toBeTruthy()
  expect(
    await ui.find({ type: 'Text', text: /state\.json 不完整/ }),
    'no stale missing-state warning before a status call',
  ).toBeUndefined()
  await ui.unmount()
})

test('a completed main turn asks the engine to capture it', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processMock(on, calls)
  on('turn.complete', (_, e) => ({ text: e.answer }))

  await start($)
  await $.turn.complete({
    answer: '好了',
    durationMs: 10,
    isAborted: false,
    turnId: 'turn-1',
    reason: 'answer',
  })

  const capture = calls.find(argv => argv.includes('capture'))
  expect(capture?.join(' ')).toContain('--session')
  expect(capture?.join(' ')).toContain(SID)
  expect(capture?.join(' ')).toContain('turn.complete')
})

test('manual capture runs the engine for the current session', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processMock(on, calls)

  await start($)
  const ran = await $.command.run({ command: 'mem', args: 'capture' })

  expect(ran?.text).toContain('已捕获当前会话')
  const capture = calls.find(argv => argv.includes('capture'))
  expect(capture?.join(' ')).toContain('--session')
  expect(capture?.join(' ')).toContain(SID)
  expect(capture?.join(' ')).toContain('manual')
})

test('a subagent turn is not captured', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processMock(on, calls)
  on('turn.complete', (_, e) => ({ text: e.answer }))

  await start($)
  await $.turn.complete({
    answer: '子任务完成',
    durationMs: 10,
    isAborted: false,
    turnId: 'turn-2',
    reason: 'answer',
    agentId: 'agent-1',
  })

  expect(calls.some(argv => argv.includes('capture'))).toBe(false)
})

test('the end of a session captures that session id', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processMock(on, calls)
  on('session.end', (_, e) => ({ sessionId: e.sessionId }))

  await start($)
  await $.session.end({
    reason: 'prompt_input_exit',
    sessionId: 'sid-ending',
    resume: { id: 'sid-ending' },
  })

  const capture = calls.find(argv => argv.includes('capture'))
  expect(capture?.join(' ')).toContain('--session sid-ending')
  expect(capture?.join(' ')).toContain('session.end')
})

test('a manual compact captures and a precompute does not', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processMock(on, calls)
  const summary = { role: 'user' as const, text: '压缩摘要', toolUses: [] }
  on('session.compact', () => ({ messages: [summary] }))

  await start($)
  await $.session.compact({ trigger: 'precompute', messages: [] })
  expect(calls.some(argv => argv.includes('capture'))).toBe(false)

  await $.session.compact({ trigger: 'manual', messages: [] })
  const capture = calls.find(argv => argv.includes('capture'))
  expect(capture?.join(' ')).toContain('session.compact:manual')
})

test('a prompt naming a project injects its brief once', async ($, on) => {
  session(on, 'D:/work/elsewhere', 'sid-unknown')
  const served = serve(on, {
    [INDEX]: INDEX_DOC,
    [PROJECT]: PROJECT_DOC,
    [STATE]: STATE_DOC,
    [BRIEF]: '# 示例项目\n\n目标：把示例功能跑通。\n',
  })
  const calls: string[][] = []
  processMock(on, calls)
  logMock(on)
  on('prompt.submit', (_, e) => ({ text: e.text, context: e.context }))

  await start($)
  const first = await $.prompt.submit({ text: '继续示例项目' })
  const injected = (first.context ?? []).join('\n')
  expect(injected).toContain('记忆管家 · 项目接续：示例项目')
  expect(injected).toContain('把示例功能跑通')
  // The brief's line breaks survive: markdown headings stay readable.
  expect(injected).toContain('示例项目\n\n目标')

  // Naming the project adopts the session through the engine; the plugin does
  // not write links.json itself.
  expect(served.writes.some(write => write.path === LINKS)).toBe(false)
  const move = calls.find(argv => argv.includes('move'))
  expect(move).toBeTruthy()
  expect(move).toContain('--no-capture')
  expect(move).toContain('示例项目')

  const second = await $.prompt.submit({ text: '接着做' })
  expect((second.context ?? []).join('\n')).not.toContain('记忆管家 · 项目接续')
})

test('a prompt naming nothing injects nothing', async ($, on) => {
  session(on, 'D:/work/elsewhere', 'sid-unknown')
  const served = serve(on, {
    [INDEX]: INDEX_DOC,
    [PROJECT]: PROJECT_DOC,
    [STATE]: STATE_DOC,
    [BRIEF]: '# 示例项目\n\n目标：把示例功能跑通。\n',
  })
  on('prompt.submit', (_, e) => ({ text: e.text, context: e.context }))

  await start($)
  const ran = await $.prompt.submit({ text: '今天天气不错' })
  expect((ran.context ?? []).join('\n')).not.toContain('记忆管家 · 项目接续')
  expect(served.writes.some(write => write.path === LINKS)).toBe(false)
})

test('a compact makes the next prompt inject again', async ($, on) => {
  session(on)
  serve(on, {
    [INDEX]: INDEX_DOC,
    [PROJECT]: PROJECT_DOC,
    [STATE]: STATE_DOC,
    [BRIEF]: '# 示例项目\n\n目标：把示例功能跑通。\n',
  })
  const calls: string[][] = []
  processMock(on, calls)
  logMock(on)
  on('prompt.submit', (_, e) => ({ text: e.text, context: e.context }))
  const summary = { role: 'user' as const, text: '压缩摘要', toolUses: [] }
  on('session.compact', () => ({ messages: [summary] }))

  await start($)
  const first = await $.prompt.submit({ text: '继续' })
  expect((first.context ?? []).join('\n')).toContain('记忆管家 · 项目接续：示例项目')

  await $.session.compact({ trigger: 'manual', messages: [] })

  const second = await $.prompt.submit({ text: '继续' })
  expect((second.context ?? []).join('\n')).toContain('记忆管家 · 项目接续：示例项目')
})

// ------------------------------------------------------- P0 commands and gates

/** Records argv, answers `--version` successfully, and scripts other replies. */
function processScript(
  on: On,
  calls: string[][],
  reply: (argv: string[]) => { exitCode?: number; stdout?: string; stderr?: string } = () => ({}),
): void {
  on('process.run', (_, e) => {
    const argv = [...e.argv]
    calls.push(argv)
    const answer = argv.includes('--version') ? {} : reply(argv)
    return {
      value: {
        exitCode: answer.exitCode ?? 0,
        stdout: answer.stdout ?? '',
        stderr: answer.stderr ?? '',
        isStdoutTruncated: false,
        isStderrTruncated: false,
      },
    }
  })
}

test('help lists the first-run commands without running the engine', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processScript(on, calls)

  await start($)
  const ran = await $.command.run({ command: 'mem', args: 'help' })

  expect(ran?.text).toContain('/mem init <项目>')
  expect(ran?.text).toContain('/mem doctor')
  expect(ran?.text).toContain('/mem forget <项目> --yes')
  expect(ran?.text).toContain('/mem rename <旧> => <新>')
  expect(ran?.text).toContain('/mem archive <项目> on|off')
  expect(ran?.text).toContain('/mem alias <项目>')
  expect(ran?.text).toContain('/mem setdir <项目>')
  expect(ran?.text).toContain('/mem manual <项目>')
  expect(ran?.text).toContain('/mem merge <源> => <目标>')
  expect(calls.some(argv => argv.some(arg => arg.endsWith('memory_engine.py')))).toBe(false)
})

test('list and doctor show the engine output verbatim', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processScript(on, calls, argv =>
    argv.includes('list')
      ? { stdout: '项目列表\n- 示例项目 · 2 个会话' }
      : { stdout: '诊断完成：0 个严重问题' },
  )

  await start($)
  const listed = await $.command.run({ command: 'mem', args: 'list' })
  expect(listed?.text).toContain('示例项目 · 2 个会话')
  expect(calls.some(argv => argv.includes('list'))).toBe(true)

  const diagnosed = await $.command.run({ command: 'mem', args: 'doctor' })
  expect(diagnosed?.text).toContain('0 个严重问题')
  expect(calls.some(argv => argv.includes('doctor'))).toBe(true)
})

test('doctor forwards prune flags to the engine', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processScript(on, calls, argv =>
    argv.includes('--prune') && argv.includes('--yes')
      ? { stdout: '[完成] 已清理 2 份旧备份。' }
      : { exitCode: 2, stdout: '备份清理预览' },
  )

  await start($)
  const preview = await $.command.run({
    command: 'mem',
    args: 'doctor --prune --keep 3',
  })
  expect(preview?.text).toContain('备份清理预览')
  const previewCall = calls.filter(
    argv => argv.includes('--prune') && !argv.includes('--yes'),
  )
  expect(previewCall.length).toBe(1)
  expect(previewCall[0]?.slice(-4)).toEqual([
    'doctor',
    '--prune',
    '--keep',
    '3',
  ])

  const confirmed = await $.command.run({
    command: 'mem',
    args: 'doctor --prune --yes',
  })
  expect(confirmed?.text).toContain('已清理')
  const yesCall = calls.filter(argv => argv.includes('--yes'))
  expect(yesCall.length).toBe(1)
  expect(yesCall[0]?.slice(-3)).toEqual(['doctor', '--prune', '--yes'])
})

test('doctor rejects --yes without --prune and never runs the engine', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processScript(on, calls)

  await start($)
  const ran = await $.command.run({ command: 'mem', args: 'doctor --yes' })
  expect(ran?.text).toContain('--prune')
  expect(
    calls.some(argv => argv.some(arg => arg.endsWith('memory_engine.py'))),
  ).toBe(false)
})

test('init creates the project and links the current session through the engine', async ($, on) => {
  session(on)
  const served = serve(on, {
    [INDEX]: JSON.stringify({ version: 1, projects: [] }),
    [LINKS]: JSON.stringify({ version: 1, links: {} }),
  })
  const calls: string[][] = []
  processScript(on, calls, argv =>
    argv.includes('init')
      ? { stdout: '已创建项目「新项目」' }
      : { stdout: '已关联当前会话' },
  )

  await start($)
  const ran = await $.command.run({ command: 'mem', args: 'init 新项目' })

  expect(ran?.text).toContain('已创建项目「新项目」')
  const init = calls.find(argv => argv.includes('init'))
  expect(init?.join(' ')).toContain('--project 新项目')
  expect(init?.join(' ')).toContain(`--cwd ${CWD}`)
  const move = calls.find(argv => argv.includes('move'))
  expect(move?.join(' ')).toContain('--session sid-current')
  expect(move?.join(' ')).toContain('--project 新项目')
  expect(served.writes.some(write => write.path === LINKS)).toBe(false)
})

test('private toggles the flag through the engine', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processScript(on, calls, () => ({ stdout: '「示例项目」已设为私密：不再自动注入。' }))

  await start($)
  const ran = await $.command.run({ command: 'mem', args: 'private 示例项目 on' })

  expect(ran?.text).toContain('不再自动注入')
  const call = calls.find(argv => argv.includes('private'))
  expect(call?.join(' ')).toContain('--project 示例项目')
  expect(call?.join(' ')).toContain('--on')
})

test('rename accepts an arrow and passes both names to the engine', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processScript(on, calls, () => ({
    stdout: '[完成] 把「示例项目」改名为「示例助手」：D:/data/projects/示例助手',
  }))

  await start($)
  const ran = await $.command.run({
    command: 'mem',
    args: 'rename 示例项目 => 示例助手',
  })

  expect(ran?.text).toContain('改名为「示例助手」')
  const call = calls.find(argv => argv.includes('rename'))
  expect(call?.join(' ')).toContain('--old 示例项目')
  expect(call?.join(' ')).toContain('--new 示例助手')
})

test('rename reports a missing new name without running the engine', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processScript(on, calls)

  await start($)
  const ran = await $.command.run({ command: 'mem', args: 'rename 示例项目' })

  expect(ran?.text).toContain('/mem rename <旧项目> => <新项目>')
  expect(calls.some(argv => argv.includes('rename'))).toBe(false)
})

test('archive toggles through the engine and redraws', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processScript(on, calls, argv =>
    argv.includes('--off')
      ? { stdout: '[完成] 「示例项目」已取消归档。' }
      : { stdout: '[完成] 「示例项目」已归档：不索引、不注入、不自动捕获。' },
  )

  await start($)
  const archived = await $.command.run({
    command: 'mem',
    args: 'archive 示例项目',
  })
  expect(archived?.text).toContain('已归档')
  expect(
    calls.find(argv => argv.includes('archive'))?.join(' '),
  ).toContain('--on')

  const restored = await $.command.run({
    command: 'mem',
    args: 'archive 示例项目 off',
  })
  expect(restored?.text).toContain('已取消归档')
  expect(
    calls.filter(argv => argv.includes('archive')).slice(-1)[0]?.join(' '),
  ).toContain('--off')
})

test('unarchive is the shorthand for archive off', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processScript(on, calls, () => ({ stdout: '[完成] 「示例项目」已取消归档。' }))

  await start($)
  const ran = await $.command.run({ command: 'mem', args: 'unarchive 示例项目' })

  expect(ran?.text).toContain('已取消归档')
  expect(
    calls.find(argv => argv.includes('archive'))?.join(' '),
  ).toContain('--off')
})

test('forget without --yes previews and does not claim deletion', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processScript(on, calls, () => ({
    exitCode: 2,
    stdout: '[预览] 将删除项目「示例项目」的档案目录。',
  }))

  await start($)
  const ran = await $.command.run({ command: 'mem', args: 'forget 示例项目' })

  expect(ran?.text).toContain('[预览]')
  expect(ran?.text).toContain('/mem forget 示例项目 --yes')
  expect(ran?.text).not.toContain('已删除项目')
  const call = calls.find(argv => argv.includes('forget'))
  expect(call?.join(' ')).not.toContain('--yes')
})

test('alias add keeps quoted project and alias as single arguments', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processScript(on, calls, () => ({ stdout: '[完成] 已添加别名。' }))

  await start($)
  const ran = await $.command.run({
    command: 'mem',
    args: 'alias "旧 名称" add "示例 助手"',
  })

  expect(ran?.text).toContain('已添加别名')
  const call = calls.find(argv => argv.includes('alias'))
  expect(call).toContain('--project')
  expect(call).toContain('旧 名称')
  expect(call).toContain('--add')
  expect(call).toContain('示例 助手')
})

test('setdir add passes a quoted Windows path intact', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processScript(on, calls, () => ({ stdout: '[完成] 已增加目录。' }))

  await start($)
  const ran = await $.command.run({
    command: 'mem',
    args: 'setdir 示例项目 add "D:\\work\\我的 项目"',
  })

  expect(ran?.text).toContain('已增加目录')
  const call = calls.find(argv => argv.includes('setdir'))
  expect(call).toContain('--project')
  expect(call).toContain('示例项目')
  expect(call).toContain('--dir')
  expect(call).toContain('D:\\work\\我的 项目')
})

test('merge previews without --yes and shows the confirm command', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processScript(on, calls, () => ({
    exitCode: 2,
    stdout: '[预览] 合并「甲项目」→「乙项目」（未写入任何文件）',
  }))

  await start($)
  const ran = await $.command.run({
    command: 'mem',
    args: 'merge 甲项目 => 乙项目',
  })

  expect(ran?.text).toContain('[预览]')
  expect(ran?.text).toContain('/mem merge 甲项目 => 乙项目 --yes')
  const call = calls.find(argv => argv.includes('merge'))
  expect(call).toContain('--source')
  expect(call).toContain('甲项目')
  expect(call).toContain('--target')
  expect(call).toContain('乙项目')
  expect(call).not.toContain('--yes')
})

test('merge --yes forwards flags and accepts quoted names', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processScript(on, calls, () => ({ stdout: '[完成] 合并完成。' }))

  await start($)
  const ran = await $.command.run({
    command: 'mem',
    args: 'merge "旧 项目" => "新 项目" --yes --include-archived --allow-private',
  })

  expect(ran?.text).toContain('合并完成')
  const call = calls.find(argv => argv.includes('merge'))
  expect(call).toContain('旧 项目')
  expect(call).toContain('新 项目')
  expect(call).toContain('--yes')
  expect(call).toContain('--include-archived')
  expect(call).toContain('--allow-private')
})

test('a removed session is not re-claimed by naming its old project', async ($, on) => {
  session(on, 'D:/work/elsewhere', 'sid-unknown')
  serve(on, {
    [INDEX]: INDEX_DOC,
    [PROJECT]: PROJECT_DOC,
    [STATE]: STATE_DOC,
    [BRIEF]: '# 示例项目\n\n目标：把示例功能跑通。\n',
    [`${PROJECT_DIR}/removed/sid-unknown.json`]: '{}',
  })
  const calls: string[][] = []
  processScript(on, calls)
  logMock(on)
  on('prompt.submit', (_, e) => ({ text: e.text, context: e.context }))

  await start($)
  const ran = await $.prompt.submit({ text: '继续示例项目' })

  expect((ran.context ?? []).join('\n')).not.toContain('记忆管家 · 项目接续')
  expect(calls.some(argv => argv.includes('move'))).toBe(false)
})

test('handoff.md is injected ahead of the longer brief.md', async ($, on) => {
  session(on, 'D:/work/elsewhere', 'sid-unknown')
  serve(on, {
    [INDEX]: INDEX_DOC,
    [PROJECT]: PROJECT_DOC,
    [STATE]: STATE_DOC,
    [BRIEF]: '# 示例项目\n\n旧的完整档案正文。\n',
    [`${PROJECT_DIR}/handoff.md`]: '# 示例项目 · 接续卡片\n\n紧凑交接：正在补测试。\n',
  })
  const calls: string[][] = []
  processScript(on, calls)
  logMock(on)
  on('prompt.submit', (_, e) => ({ text: e.text, context: e.context }))

  await start($)
  const ran = await $.prompt.submit({ text: '继续示例项目' })
  const injected = (ran.context ?? []).join('\n')

  expect(injected).toContain('紧凑交接：正在补测试')
  expect(injected).not.toContain('旧的完整档案正文')
})

test('capture skip is reported as not captured', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processScript(on, calls, argv =>
    argv.includes('capture')
      ? { exitCode: 2, stdout: '会话没有新内容，未更新档案。' }
      : {},
  )

  await start($)
  const ran = await $.command.run({ command: 'mem', args: 'capture' })

  expect(ran?.text).toContain('未捕获：会话没有新内容')
  expect(ran?.text).not.toContain('已捕获当前会话')
})

test('sessions asks the engine for the current project and current session', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processScript(on, calls, argv =>
    argv.includes('sessions')
      ? { stdout: '示例项目 · 会话 2 个\n  1. 2026-12-11 10:00  8 轮  sid-curr  示例会话一 · ← 当前' }
      : {},
  )

  await start($)
  const ran = await $.command.run({ command: 'mem', args: 'sessions' })

  expect(ran?.text).toContain('示例项目 · 会话 2 个')
  const call = calls.find(argv => argv.includes('sessions'))
  expect(call?.join(' ')).toContain('--project 示例项目')
  expect(call?.join(' ')).toContain('--current sid-current')
})

test('history asks the engine for the requested number of entries', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processScript(on, calls, argv =>
    argv.includes('history')
      ? { stdout: '最近操作（共 2 条，可撤回 1 条）：\n  12-12 12:00  移动  把会话移回' }
      : {},
  )

  await start($)
  const ran = await $.command.run({ command: 'mem', args: 'history 3' })

  expect(ran?.text).toContain('可撤回 1 条')
  const call = calls.find(argv => argv.includes('history'))
  expect(call?.join(' ')).toContain('--limit 3')
})

test('undo runs the engine and redraws the pane', async ($, on) => {
  let opens = 0
  session(on, CWD, SID, () => { opens += 1 })
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processScript(on, calls, argv =>
    argv.includes('undo')
      ? { stdout: '[完成] 已撤回：把会话 sid-curr 移回「示例项目」' }
      : {},
  )

  await start($)
  const ran = await $.command.run({ command: 'mem', args: 'undo' })

  expect(ran?.text).toContain('已撤回')
  expect(calls.some(argv => argv.includes('undo'))).toBe(true)
  expect(opens).toBeGreaterThan(0)
})

test('manual show and append forward quoted text to the engine', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processScript(on, calls, argv =>
    argv.includes('manual')
      ? { stdout: '手动备注已更新。' }
      : {},
  )

  await start($)
  const shown = await $.command.run({
    command: 'mem',
    args: 'manual 示例项目 show',
  })
  expect(shown?.text).toContain('手动备注')
  const showCall = calls.find(argv => argv.includes('manual'))
  expect(showCall?.join(' ')).toContain('--project 示例项目')
  expect(showCall).toContain('--show')

  const appended = await $.command.run({
    command: 'mem',
    args: 'manual 示例项目 append "不要动 D 盘素材"',
  })
  expect(appended?.text).toContain('手动备注')
  const appendCall = calls.filter(argv => argv.includes('manual')).at(-1)
  expect(appendCall).toContain('--append=不要动 D 盘素材')
  expect(appendCall).not.toContain('--set')
})

test('manual shorthand appends instead of replacing', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processScript(on, calls, argv =>
    argv.includes('manual') ? { stdout: '已追加。' } : {},
  )

  await start($)
  await $.command.run({
    command: 'mem',
    args: 'manual 示例项目 记住：只改 D 盘',
  })
  const call = calls.find(argv => argv.includes('manual'))
  expect(call).toContain('--append=记住：只改 D 盘')
  expect(call).not.toContain('--set=记住：只改 D 盘')
})

test('status and the pane show the last capture time', async ($, on) => {
  session(on)
  const project = JSON.stringify({
    ...JSON.parse(PROJECT_DOC),
    last_capture_at: '2026-12-12T09:30:00+08:00',
  })
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: project, [STATE]: STATE_DOC })

  await start($)
  const ran = await $.command.run({ command: 'mem' })
  expect(ran?.text).toContain('上次捕获')

  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })
  expect(await ui.find({ type: 'Text', text: /上次捕获/ })).toBeTruthy()
  await ui.unmount()
})

test('session start pins the current project on the status line', async ($, on) => {
  const statuses: Array<string | undefined> = []
  on('ui.status', (_, e) => {
    statuses.push(e.text)
    return { value: undefined }
  })
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })

  await start($)
  expect(statuses).toContain('记忆管家 · 示例项目')
})

test('first run shows three steps and can be dismissed', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  expect(await ui.find({ type: 'Text', text: /三步接上记忆/ })).toBeTruthy()
  expect(
    await ui.find({ type: 'Text', text: /新会话会自动带上项目档案/ }),
  ).toBeTruthy()
  expect(await ui.find({ key: 'panel-guide-dismiss' })).toBeTruthy()

  await ui.press({ key: 'panel-guide-dismiss' })
  expect(await ui.find({ type: 'Text', text: /三步接上记忆/ })).toBeUndefined()
  await ui.unmount()
})

test('a remembered dismissal keeps the guide away in a new session', async ($, on) => {
  mock.store(on, { 'onboarded-v1': true })
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  expect(await ui.find({ type: 'Text', text: /三步接上记忆/ })).toBeUndefined()

  // "Show the guide again" must override a stored dismissal in this session.
  await ui.press({ key: 'panel-help' })
  await ui.press({ key: 'panel-guide-reset' })
  expect(await ui.find({ type: 'Text', text: /三步接上记忆/ })).toBeTruthy()
  await ui.unmount()
})

test('dismissing the guide confirms it will stay away', async ($, on) => {
  mock.store(on)
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })
  expect(await ui.find({ type: 'Text', text: /三步接上记忆/ })).toBeTruthy()

  await ui.press({ key: 'panel-guide-dismiss' })
  // The success wording is only shown after `$.store.set` resolves; a failed
  // write says the guide is hidden for this session only.
  expect(
    await ui.find({ type: 'Text', text: /已记住：以后打开面板不再显示三步引导/ }),
  ).toBeTruthy()
  await ui.unmount()
})

test('an empty pane creates a project and links the session', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: JSON.stringify({ version: 1, projects: [] }) })
  const calls: string[][] = []
  on('process.run', (_, e) => {
    calls.push([...e.argv])
    return {
      value: {
        exitCode: 0,
        stdout: e.argv.includes('init')
          ? '[完成] 已创建项目「新项目」\n  下一步：/mem link 新项目 把这个会话接进去。'
          : '',
        stderr: '',
        isStdoutTruncated: false,
        isStderrTruncated: false,
      },
    }
  })

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  // With no archives at all, the create form is already in front of the user.
  expect(await ui.find({ key: 'panel-create-name' })).toBeTruthy()
  expect(await ui.find({ key: 'panel-action-create' })).toBeUndefined()

  await ui.input({ key: 'panel-create-name', text: '新项目', kind: 'change' })
  await ui.press({ key: 'panel-create-submit' })

  const init = calls.find(argv => argv.includes('init'))
  expect(init?.join(' ')).toContain('--project 新项目')
  const move = calls.find(argv => argv.includes('move'))
  expect(move?.join(' ')).toContain('--project 新项目')
  expect(
    await ui.find({ type: 'Text', text: /已把当前会话关联到「新项目」/ }),
  ).toBeTruthy()
  // The engine's "next, run /mem link" line is stripped: init already linked.
  expect(
    await ui.find({ type: 'Text', text: /下一步：\/mem link/ }),
  ).toBeUndefined()
  expect(await ui.find({ key: 'panel-create-name' })).toBeUndefined()
  await ui.unmount()
})

test('creating while linked asks before moving the session', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processMock(on, calls)

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  await ui.press({ key: 'panel-action-create' })
  await ui.input({ key: 'panel-create-name', text: '另一个项目', kind: 'change' })
  await ui.press({ key: 'panel-create-submit' })

  expect(
    await ui.find({ type: 'Text', text: /当前会话已在「示例项目」/ }),
  ).toBeTruthy()
  expect(await ui.find({ key: 'panel-create-confirm' })).toBeTruthy()
  expect(calls.some(argv => argv.includes('init'))).toBe(false)

  await ui.press({ key: 'panel-create-confirm' })
  const init = calls.find(argv => argv.includes('init'))
  expect(init?.join(' ')).toContain('--project 另一个项目')
  const move = calls.find(argv => argv.includes('move'))
  expect(move?.join(' ')).toContain('--project 另一个项目')
  await ui.unmount()
})

test('a name that resolves to another project is refused before creating', async ($, on) => {
  session(on)
  const index = JSON.stringify({
    version: 1,
    projects: [
      {
        name: '示例项目',
        aliases: ['示例'],
        sessions: 2,
        path: 'projects/示例项目',
      },
      {
        name: '记忆管家',
        aliases: ['管家'],
        sessions: 0,
        path: 'projects/记忆管家',
      },
    ],
  })
  serve(on, { [INDEX]: index, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const calls: string[][] = []
  processMock(on, calls)

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  await ui.press({ key: 'panel-action-create' })
  // Whitespace is ignored by the engine's name comparison.
  await ui.input({ key: 'panel-create-name', text: '管 家', kind: 'change' })
  await ui.press({ key: 'panel-create-submit' })

  expect(
    await ui.find({ type: 'Text', text: /已经有「记忆管家」了/ }),
  ).toBeTruthy()
  expect(await ui.find({ key: 'panel-create-name' })).toBeTruthy()
  expect(calls.some(argv => argv.includes('init'))).toBe(false)
  await ui.unmount()
})

test('a failed create keeps the typed name and the form', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: JSON.stringify({ version: 1, projects: [] }) })
  const calls: string[][] = []
  processMock(on, calls, 'init')

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  await ui.input({ key: 'panel-create-name', text: '新项目', kind: 'change' })
  await ui.press({ key: 'panel-create-submit' })

  expect(await ui.find({ type: 'Text', text: /\[跳过\]/ })).toBeTruthy()
  expect(await ui.find({ key: 'panel-create-name' })).toBeTruthy()
  expect((await ui.find({ key: 'panel-create-name' }))?.props.value).toBe('新项目')
  expect(calls.some(argv => argv.includes('move'))).toBe(false)
  await ui.unmount()
})

test('switching projects clears a pending link confirmation', async ($, on) => {
  session(on)
  const secondProject = '记忆管家'
  const secondDir = `${ROOT}/projects/${secondProject}`
  const index = JSON.stringify({
    version: 1,
    projects: [
      {
        name: '示例项目',
        aliases: ['示例'],
        sessions: 2,
        path: 'projects/示例项目',
      },
      {
        name: secondProject,
        aliases: [],
        sessions: 0,
        path: `projects/${secondProject}`,
      },
    ],
  })
  serve(on, {
    [INDEX]: index,
    [PROJECT]: PROJECT_DOC,
    [STATE]: STATE_DOC,
    [`${secondDir}/project.json`]: JSON.stringify({
      name: secondProject,
      aliases: [],
      session_ids: [],
      groups: [],
    }),
    [`${secondDir}/state.json`]: JSON.stringify({ sessions: [] }),
  })

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  await ui.select({ key: 'panel-project', value: secondProject })
  await ui.press({ key: 'panel-link' })
  expect(await ui.find({ key: 'panel-confirm-yes' })).toBeTruthy()

  // Switching views drops a half-finished confirmation, so it can never be
  // applied to a project the person is no longer looking at.
  await ui.select({ key: 'panel-project', value: '示例项目' })
  expect(await ui.find({ key: 'panel-confirm-yes' })).toBeUndefined()
  expect(await ui.find({ key: 'panel-action-create' })).toBeTruthy()
  await ui.unmount()
})

test('a prompt that adopts a project updates an open pane', async ($, on) => {
  const served = serve(on, {
    [INDEX]: INDEX_DOC,
    [PROJECT]: PROJECT_DOC,
    [STATE]: STATE_DOC,
    [BRIEF]: '# 示例项目\n\n目标：把示例功能跑通。\n',
  })
  session(on, 'D:/work/elsewhere', 'sid-unknown')
  logMock(on)
  on('prompt.submit', (_, e) => ({ text: e.text, context: e.context }))
  on('process.run', (_, e) => {
    if (e.argv.includes('move')) {
      served.files.set(
        LINKS,
        JSON.stringify({
          version: 1,
          links: { 'sid-unknown': { project: '示例项目' } },
        }),
      )
    }
    return {
      value: {
        exitCode: 0,
        stdout: '',
        stderr: '',
        isStdoutTruncated: false,
        isStderrTruncated: false,
      },
    }
  })

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })
  expect(await ui.find({ type: 'Text', text: /未接进项目/ })).toBeTruthy()

  await $.prompt.submit({ text: '继续示例项目' })
  expect(
    await ui.find({ type: 'Text', text: /新会话会自动接续/ }),
  ).toBeTruthy()

  // The create confirmation reads ownership at submit time, not the stale draw.
  await ui.press({ key: 'panel-action-create' })
  await ui.input({ key: 'panel-create-name', text: '新项目', kind: 'change' })
  await ui.press({ key: 'panel-create-submit' })
  expect(
    await ui.find({ type: 'Text', text: /当前会话已在「示例项目」/ }),
  ).toBeTruthy()
  await ui.press({ key: 'panel-create-cancel' })
  await ui.unmount()
})

test('a broken link offers the data check', async ($, on) => {
  session(on)
  serve(on, {
    [INDEX]: INDEX_DOC,
    [PROJECT]: PROJECT_DOC,
    [STATE]: STATE_DOC,
    [LINKS]: JSON.stringify({
      version: 1,
      links: { [SID]: { project: '已删除项目' } },
    }),
  })
  const calls: string[][] = []
  processMock(on, calls)

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  expect(await ui.find({ type: 'Text', text: /关联失效/ })).toBeTruthy()
  // The banner itself, not only the header chip, must explain the broken link.
  expect(
    await ui.find({
      type: 'Text',
      text: /关联记录指向的项目「已删除项目」已不存在/,
    }),
  ).toBeTruthy()
  expect(await ui.find({ key: 'panel-action-doctor' })).toBeTruthy()
  await ui.press({ key: 'panel-action-doctor' })

  const doctor = calls.find(argv => argv.includes('doctor'))
  expect(doctor).toBeTruthy()
  await ui.unmount()
})

test('a missing state file offers the data check', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC })
  const calls: string[][] = []
  processMock(on, calls)

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  expect(
    await ui.find({ type: 'Text', text: /state\.json 不存在/ }),
  ).toBeTruthy()
  expect(await ui.find({ key: 'panel-action-doctor' })).toBeTruthy()
  await ui.press({ key: 'panel-action-doctor' })
  expect(calls.some(argv => argv.includes('doctor'))).toBe(true)
  await ui.unmount()
})

test('a broken state file offers the data check', async ($, on) => {
  session(on)
  serve(on, {
    [INDEX]: INDEX_DOC,
    [PROJECT]: PROJECT_DOC,
    [STATE]: '{ not json',
  })
  const calls: string[][] = []
  processMock(on, calls)

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  expect(await ui.find({ type: 'Text', text: /读取失败/ })).toBeTruthy()
  expect(await ui.find({ key: 'panel-action-doctor' })).toBeTruthy()
  await ui.press({ key: 'panel-action-doctor' })
  expect(calls.some(argv => argv.includes('doctor'))).toBe(true)
  await ui.unmount()
})

test('a missing index offers the data check', async ($, on) => {
  session(on)
  serve(on, {})
  const calls: string[][] = []
  processMock(on, calls)

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  expect(
    await ui.find({ type: 'Text', text: /未找到记忆数据/ }),
  ).toBeTruthy()
  expect(await ui.find({ key: 'panel-action-doctor' })).toBeTruthy()
  await ui.press({ key: 'panel-action-doctor' })
  expect(calls.some(argv => argv.includes('doctor'))).toBe(true)
  await ui.unmount()
})

test('help groups commands and can open the guide again', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  // The guide's own help button opens the same drawer.
  await ui.press({ key: 'panel-guide-help' })
  expect(await ui.find({ type: 'Text', text: /按你想做的事分类/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /三步接上记忆/ })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: '接上项目' })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: '记录进展' })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: '整理会话' })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: '出问题' })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: '新建项目' })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: '/mem remove' })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: '/mem restore [项目]' })).toBeTruthy()
  expect(
    await ui.find({ type: 'Text', text: /终端里运行 \/mem help/ }),
  ).toBeTruthy()
  const commandText = (
    await ui.findAll({ type: 'Text', text: '/mem remove' })
  ).find(node => node.props.color === 'claude')
  expect(commandText, 'commands are highlighted').toBeTruthy()

  await ui.press({ key: 'panel-guide-reset' })
  expect(await ui.find({ type: 'Text', text: /三步接上记忆/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /按你想做的事分类/ })).toBeUndefined()

  await ui.press({ key: 'panel-guide-dismiss' })
  await ui.press({ key: 'panel-help' })
  expect(await ui.find({ type: 'Text', text: /按你想做的事分类/ })).toBeTruthy()
  await ui.press({ key: 'panel-help' })
  expect(await ui.find({ type: 'Text', text: /按你想做的事分类/ })).toBeUndefined()
  await ui.unmount()
})

test('a search stays clearable when the index is missing', async ($, on) => {
  session(on)
  serve(on, {})
  processMock(on, [])

  await start($)
  await $.command.run({ command: 'mem', args: 'search 没有这个词' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  expect(await ui.find({ type: 'Text', text: /搜索「没有这个词」/ })).toBeTruthy()
  expect(await ui.find({ key: 'panel-action-clear' })).toBeTruthy()
  await ui.press({ key: 'panel-action-clear' })
  expect(await ui.find({ type: 'Text', text: /搜索「没有这个词」/ })).toBeUndefined()
  await ui.unmount()
})

test('a search without hits can be cleared in place', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })

  await start($)
  await $.command.run({ command: 'mem', args: 'search 没有这个词' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  expect(await ui.find({ type: 'Text', text: /搜索「没有这个词」/ })).toBeTruthy()
  expect(await ui.find({ key: 'panel-action-clear' })).toBeTruthy()

  // Typing into the search field fills the atom the clear button resets.
  await ui.input({ key: 'panel-search', text: '没有这个词', kind: 'change' })
  expect((await ui.find({ key: 'panel-search' }))?.props.value).toBe('没有这个词')
  await ui.press({ key: 'panel-action-clear' })

  expect(await ui.find({ type: 'Text', text: /搜索「没有这个词」/ })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: /已清除搜索/ })).toBeTruthy()
  expect((await ui.find({ key: 'panel-search' }))?.props.value).toBe('')
  await ui.unmount()
})

test('a recent file row copies its full path and folds spellings', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const copied: string[] = []
  const toasts: string[] = []
  on('ui.copy', (_, e) => {
    copied.push(e.text)
    return { value: { isCopied: true } }
  })
  on('ui.toast', (_, e) => {
    toasts.push(e.text)
    return { value: undefined }
  })

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  // Seven raw rows fold into six files: main.py appears twice with different
  // slash style and drive case, so its edits add up to 99.
  expect(await ui.find({ type: 'Text', text: '最近改动文件' })).toBeTruthy()
  expect(
    await ui.find({ type: 'Text', text: /修改 99 次 · 2 个会话/ }),
  ).toBeTruthy()
  expect(await ui.find({ key: 'panel-file-5' })).toBeUndefined()
  expect((await ui.find({ key: 'panel-expand-files' }))?.props.label).toBe(
    '还有 1 个文件',
  )

  await ui.press({ key: 'panel-file-0' })
  expect(copied).toEqual(['D:\\demo\\示例项目\\src\\main.py'])
  expect(toasts.some(text => text.includes('已复制文件路径'))).toBe(true)

  await ui.press({ key: 'panel-expand-files' })
  expect(await ui.find({ key: 'panel-file-5' })).toBeTruthy()
  expect((await ui.find({ key: 'panel-expand-files' }))?.props.label).toBe(
    '收起文件',
  )
  await ui.unmount()
})

test('a successful refresh says so in a toast', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })
  const toasts: string[] = []
  on('ui.toast', (_, e) => {
    toasts.push(e.text)
    return { value: undefined }
  })

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  await ui.press({ key: 'panel-refresh' })
  expect(toasts.some(text => text.includes('记忆已刷新'))).toBe(true)
  await ui.unmount()
})

test('a widget shows a glance without controls', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({
    ...PANE,
    surface: 'desktop',
    props: { ...PANE.props, placement: 'widget', bodyColumns: 40 },
  })

  expect(
    await ui.find({ type: 'Text', text: '记忆管家 · 示例项目' }),
  ).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: '补测试和文档' })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /待办 3 项/ })).toBeTruthy()
  // A widget click may never reach the pane, so it must not draw controls.
  expect(await ui.findAll({ type: 'Button' })).toHaveLength(0)
  expect(await ui.find({ key: 'panel-search' })).toBeUndefined()
  await ui.unmount()
})

test('a narrow pane shortens labels and keeps actions reachable', async ($, on) => {
  session(on)
  serve(on, { [INDEX]: INDEX_DOC, [PROJECT]: PROJECT_DOC, [STATE]: STATE_DOC })

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({
    ...PANE,
    surface: 'vscode',
    props: { ...PANE.props, bodyColumns: 40 },
  })

  expect(await ui.find({ type: 'Text', text: '[已接进]' })).toBeTruthy()
  expect((await ui.find({ key: 'panel-remove' }))?.props.label).toBe('移出')
  expect((await ui.find({ key: 'panel-search' }))?.props.placeholder).toBe('搜索')
  expect(
    await ui.find({
      type: 'Text',
      text: /更新 \d{2}-\d{2} \d{2}:\d{2} · 2 会话/,
    }),
  ).toBeTruthy()
  expect(
    await ui.find({ type: 'Text', text: '? 帮助 · /mem help · 滚轮滚动' }),
  ).toBeTruthy()
  await ui.unmount()
})

test('viewing another project keeps the session actions hidden', async ($, on) => {
  const second = '记忆管家'
  const secondDir = `${ROOT}/projects/${second}`
  const index = JSON.stringify({
    version: 1,
    updated_at: '2026-12-11T11:00:00Z',
    projects: [
      {
        name: '示例项目',
        aliases: ['示例'],
        sessions: 2,
        last_active: '2026-12-11T11:00:00Z',
        path: 'projects/示例项目',
      },
      {
        name: second,
        aliases: [],
        sessions: 1,
        last_active: '2026-12-11T10:00:00Z',
        path: `projects/${second}`,
      },
    ],
  })
  serve(on, {
    [INDEX]: index,
    [PROJECT]: PROJECT_DOC,
    [STATE]: STATE_DOC,
    [`${secondDir}/project.json`]: JSON.stringify({
      name: second,
      aliases: [],
      session_ids: [],
      groups: [],
    }),
    [`${secondDir}/state.json`]: JSON.stringify({
      goal: '记忆管家自己的目标',
      current_work: '',
      todos: [],
      decisions: [],
      files: [],
      sessions: [],
      updated_at: '2026-12-11T10:00:00Z',
    }),
  })
  session(on)

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  expect(await ui.find({ key: 'panel-capture' })).toBeTruthy()
  expect(await ui.find({ key: 'panel-remove' })).toBeTruthy()
  expect(await ui.find({ key: 'panel-action-create' })).toBeTruthy()

  await ui.select({ key: 'panel-project', value: second })
  expect(
    await ui.find({ type: 'Text', text: /只读查看「记忆管家」/ }),
  ).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /记忆管家自己的目标/ })).toBeTruthy()
  expect(await ui.find({ key: 'panel-capture' })).toBeUndefined()
  expect(await ui.find({ key: 'panel-remove' })).toBeUndefined()
  expect(await ui.find({ key: 'panel-action-create' })).toBeUndefined()
  expect(await ui.find({ key: 'panel-link' })).toBeTruthy()

  await ui.select({ key: 'panel-project', value: '示例项目' })
  expect(await ui.find({ key: 'panel-capture' })).toBeTruthy()
  expect(await ui.find({ key: 'panel-remove' })).toBeTruthy()
  expect(await ui.find({ key: 'panel-action-create' })).toBeTruthy()
  await ui.unmount()
})

test('each project keeps its own expanded sections', async ($, on) => {
  const second = '记忆管家'
  const secondDir = `${ROOT}/projects/${second}`
  const lines = (mark: string): string =>
    Array.from({ length: 8 }, (_, index) => `${mark}${index + 1}`).join('\n')
  const firstState = JSON.stringify({
    goal: '第一个项目',
    current_work: lines('甲线'),
    next_step: '',
    todos: [],
    decisions: [],
    files: [],
    sessions: [],
    updated_at: '2026-12-11T11:00:00Z',
  })
  const secondState = JSON.stringify({
    goal: '第二个项目',
    current_work: lines('乙线'),
    next_step: '',
    todos: [],
    decisions: [],
    files: [],
    sessions: [],
    updated_at: '2026-12-11T10:00:00Z',
  })
  const index = JSON.stringify({
    version: 1,
    updated_at: '2026-12-11T11:00:00Z',
    projects: [
      {
        name: '示例项目',
        aliases: ['示例'],
        sessions: 2,
        last_active: '2026-12-11T11:00:00Z',
        path: 'projects/示例项目',
      },
      {
        name: second,
        aliases: [],
        sessions: 1,
        last_active: '2026-12-11T10:00:00Z',
        path: `projects/${second}`,
      },
    ],
  })
  serve(on, {
    [INDEX]: index,
    [PROJECT]: PROJECT_DOC,
    [STATE]: firstState,
    [`${secondDir}/project.json`]: JSON.stringify({
      name: second,
      aliases: [],
      session_ids: [],
      groups: [],
    }),
    [`${secondDir}/state.json`]: secondState,
  })
  session(on)

  await start($)
  await $.command.run({ command: 'mem' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  // The preview stops at six lines; expanding reveals the rest.
  expect(await ui.find({ type: 'Text', text: '甲线8' })).toBeUndefined()
  await ui.press({ key: 'panel-expand-work' })
  expect(await ui.find({ type: 'Text', text: '甲线8' })).toBeTruthy()

  // The second project starts folded: expansion is remembered per project.
  await ui.select({ key: 'panel-project', value: second })
  expect(await ui.find({ type: 'Text', text: '乙线8' })).toBeUndefined()
  expect(await ui.find({ key: 'panel-expand-work' })).toBeTruthy()

  // Coming back to the first project finds its section still open.
  await ui.select({ key: 'panel-project', value: '示例项目' })
  expect(await ui.find({ type: 'Text', text: '甲线8' })).toBeTruthy()
  await ui.unmount()
})

test('a search with too many project hits says it was cut', async ($, on) => {
  const projects = Array.from({ length: 6 }, (_, index) => ({
    name: `甲项目${index + 1}`,
    aliases: [],
    sessions: 1,
    last_active: '2026-12-11T11:00:00Z',
    path: `projects/甲项目${index + 1}`,
  }))
  const index = JSON.stringify({
    version: 1,
    updated_at: '2026-12-11T11:00:00Z',
    projects,
  })
  session(on)
  serve(on, { [INDEX]: index })

  await start($)
  await $.command.run({ command: 'mem', args: 'search 甲' })
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  expect(await ui.find({ type: 'Text', text: /搜索「甲」/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /结果过多/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /只显示前 4 条/ })).toBeTruthy()
  await ui.unmount()
})
