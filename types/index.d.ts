export type SnapshotStatus =
  | 'idle'
  | 'ready'
  | 'no-index'
  | 'empty'
  | 'no-match'
  | 'project-missing'
  | 'linked-missing'
  | 'error'

export type ProjectSummary = {
  name: string
  aliases: string[]
  sessions: number
  lastActive: string
  path: string
  isIncomplete: boolean
}

export type SnapshotDecision = {
  at: string
  question: string
  answer: string
  /** "ask" for AskUserQuestion decisions; absent in older state.json files. */
  source?: string
  /** "confirmed" for answers the user picked. */
  status?: string
  session?: string
}

export type SnapshotDecisionCandidate = {
  text: string
  kind: string
  at: string
  session: string
  status: string
}

export type SnapshotSession = {
  id: string
  title: string
  lastAt: string
  humanTurns: number
}

/** A file the captured sessions touched, most edited first. */
export type SnapshotFile = {
  path: string
  edits: number
  sessions: number
}

export type SnapshotVerification = {
  status: string
  label: string
  checkedAt: string
  summary: string
  reasons: string[]
  /** Optional structured signals from newer engines. */
  gitDirty?: boolean
  headChanged?: boolean
}

export type SnapshotProjectState = {
  goal: string
  currentWork: string
  nextStep: string
  problems: string
  decisionCandidates: SnapshotDecisionCandidate[]
  pendingStale: boolean
  verification: SnapshotVerification | null
  todos: string[]
  decisions: SnapshotDecision[]
  files: SnapshotFile[]
  sessions: SnapshotSession[]
  updatedAt: string
}

export type SearchHitKind = 'project' | 'session' | 'archive'

export type SearchHit = {
  kind: SearchHitKind
  project: string
  text: string
}

export type SnapshotSearch = {
  keyword: string
  hits: SearchHit[]
  isTruncated: boolean
}

export type Snapshot = {
  loadedAt: string
  status: SnapshotStatus
  root: string
  matchKind: 'link' | 'session' | 'cwd' | ''
  cwd: string
  currentSessionId: string
  project: string
  projectState: SnapshotProjectState | null
  lastCaptureAt: string
  projects: ProjectSummary[]
  search: SnapshotSearch | null
  warning: string
  error: string
}

export type PanelViewState = {
  project: string
}

export type PanelNoticeState = {
  text: string
}

export type PanelSearchState = {
  text: string
}

export type PanelConfirmState = {
  kind: '' | 'link' | 'remove'
  project: string
}

export type PanelSectionKey =
  | 'work'
  | 'todos'
  | 'decisions'
  | 'sessions'
  | 'files'

/** Which sections a project had open; keyed by project so switching keeps it. */
export type PanelExpandState = {
  byProject: Record<string, Partial<Record<PanelSectionKey, boolean>>>
}

export type PanelGuideState = {
  dismissed: boolean
  forced: boolean
}

export type PanelHelpState = {
  open: boolean
}

export type PanelCreateState = {
  open: boolean
  name: string
  confirm: boolean
  busy: boolean
  dismissed: boolean
  source: string
}

declare module 'claude-code' {
  interface PluginState {
    'memory-butler': {
      snapshot: Shaped<Snapshot>
      'panel-view': Shaped<PanelViewState>
      'panel-notice': Shaped<PanelNoticeState>
      'panel-search': Shaped<PanelSearchState>
      'panel-confirm': Shaped<PanelConfirmState>
      'panel-expand': Shaped<PanelExpandState>
      'panel-guide': Shaped<PanelGuideState>
      'panel-help': Shaped<PanelHelpState>
      'panel-create': Shaped<PanelCreateState>
    }
  }
}
