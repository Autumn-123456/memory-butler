// Pure prompt-to-project matching and adoption-dialog choices.
// No host imports: unit tests exercise every rule directly, and register.tsx
// only supplies the keyword lists and acts on the answer.

export type PromptMatchInput = {
  name: string
  keywords: readonly string[]
}

export type PromptMatchHit = {
  index: number
  name: string
  /**
   * `exact`: the project name/alias/group name itself appeared.
   * `fuzzy`: a three-Han prefix or a two-character Latin/digit keyword matched.
   */
  tier: 'exact' | 'fuzzy'
  /** The full keyword that matched, or the three-Han prefix that matched. */
  keyword: string
  /** The text found in the normalized prompt. */
  matched: string
  length: number
  start: number
  end: number
}

export type PromptMatchResult =
  | { kind: 'none' }
  | { kind: 'unique'; hit: PromptMatchHit }
  | { kind: 'ambiguous'; hits: PromptMatchHit[] }

type RawHit = Omit<PromptMatchHit, 'index' | 'name'> & { rank: number }

const HAN_RUN = /[㐀-鿿]{3,}/
const HAS_LATIN = /[a-z0-9]/
const ALNUM = /[a-z0-9]/

function normalize(text: string): string {
  return text.replace(/\s+/g, '').toLowerCase()
}

/**
 * A Latin/digit keyword must stand on its own token. Hyphens and underscores
 * only continue the token when an alphanumeric sits beyond them, so
 * "Demo-System" does not match inside "Demo-System-Research", while
 * "AI-项目" still counts as a standalone "AI".
 */
function boundaryOk(text: string, start: number, end: number): boolean {
  if (start > 0) {
    const prev = text[start - 1]!
    if (ALNUM.test(prev)) return false
    if (/[-_]/.test(prev) && start > 1 && ALNUM.test(text[start - 2]!)) {
      return false
    }
  }
  if (end < text.length) {
    const next = text[end]!
    if (ALNUM.test(next)) return false
    if (/[-_]/.test(next) && end + 1 < text.length && ALNUM.test(text[end + 1]!)) {
      return false
    }
  }
  return true
}

function hanPrefixOf(keyword: string): string {
  const run = keyword.match(HAN_RUN)
  return run ? run[0].slice(0, 3) : ''
}

function findOccurrences(text: string, needle: string): number[] {
  const out: number[] = []
  if (!needle) return out
  let from = 0
  while (from <= text.length - needle.length) {
    const at = text.indexOf(needle, from)
    if (at < 0) break
    out.push(at)
    from = at + 1
  }
  return out
}

function entryHits(input: PromptMatchInput, text: string): RawHit[] {
  const hits: RawHit[] = []
  const seen = new Set<string>()
  for (const rawKeyword of input.keywords) {
    const keyword = normalize(rawKeyword)
    if (!keyword || seen.has(keyword)) continue
    seen.add(keyword)
    const hasLatin = HAS_LATIN.test(keyword)
    // Two-character Han names/aliases appear in ordinary prose far too often;
    // they keep using /mem link. Latin/number keywords stay at two.
    const minimum = hasLatin ? 2 : 3
    if (keyword.length < minimum) continue
    const shortLatin = hasLatin && keyword.length <= 2
    for (const at of findOccurrences(text, keyword)) {
      if (hasLatin && !boundaryOk(text, at, at + keyword.length)) continue
      hits.push({
        tier: shortLatin ? 'fuzzy' : 'exact',
        keyword,
        matched: keyword,
        length: keyword.length,
        start: at,
        end: at + keyword.length,
        rank: shortLatin ? 2 : 3,
      })
    }
    const prefix = hanPrefixOf(keyword)
    if (prefix && prefix !== keyword) {
      for (const at of findOccurrences(text, prefix)) {
        hits.push({
          tier: 'fuzzy',
          keyword,
          matched: prefix,
          length: prefix.length,
          start: at,
          end: at + prefix.length,
          rank: 1,
        })
      }
    }
  }
  return hits
}

function better(a: RawHit, b: RawHit): boolean {
  if (a.rank !== b.rank) return a.rank > b.rank
  return a.length > b.length
}

function bestOf(hits: readonly RawHit[]): RawHit | null {
  let best: RawHit | null = null
  for (const hit of hits) {
    if (!best || better(hit, best)) best = hit
  }
  return best
}

/**
 * Find which projects a prompt names.
 *
 * - Exact full-name/alias/group matches are `exact` (a two-character
 *   Latin/digit keyword is `fuzzy`, needing confirmation).
 * - A three-Han prefix of a longer name is `fuzzy`.
 * - A match whose text sits entirely inside a longer match of another project
 *   is dropped, so "Demo-System-Research" names the long project alone.
 * - Two or more remaining projects are returned as `ambiguous`.
 */
export function matchPromptProjects(
  inputs: readonly PromptMatchInput[],
  prompt: string,
): PromptMatchResult {
  const text = normalize(prompt)
  if (!text) return { kind: 'none' }
  const all: RawHit[][] = []
  const chosen: Array<{ index: number; raw: RawHit }> = []

  for (let index = 0; index < inputs.length; index++) {
    const hits = entryHits(inputs[index]!, text)
    all.push(hits)
    const best = bestOf(hits)
    if (best) chosen.push({ index, raw: best })
  }

  if (chosen.length === 0) return { kind: 'none' }

  const kept = chosen.filter(({ index, raw }) => {
    for (let other = 0; other < all.length; other++) {
      if (other === index) continue
      for (const span of all[other]!) {
        if (span.length <= raw.length) continue
        if (span.start <= raw.start && span.end >= raw.end) return false
      }
    }
    return true
  })

  const hits: PromptMatchHit[] = kept.map(({ index, raw }) => ({
    index,
    name: inputs[index]!.name,
    tier: raw.tier,
    keyword: raw.keyword,
    matched: raw.matched,
    length: raw.length,
    start: raw.start,
    end: raw.end,
  }))

  if (hits.length === 1) return { kind: 'unique', hit: hits[0]! }
  if (hits.length > 1) return { kind: 'ambiguous', hits }
  return { kind: 'none' }
}

export const ADOPT_LABEL = '接入并加载记忆'
export const LOAD_ONLY_LABEL = '只加载记忆，不关联'
export const DECLINE_LABEL = '不接入'
export const NONE_LABEL = '都不是'

export type AdoptionChoice =
  | { kind: 'adopt'; project: string }
  | { kind: 'load-only' }
  | { kind: 'decline' }

export function adoptionOptions(candidateNames: readonly string[]): string[] {
  if (candidateNames.length <= 1) {
    return [ADOPT_LABEL, LOAD_ONLY_LABEL, DECLINE_LABEL]
  }
  return [...candidateNames.slice(0, 3), NONE_LABEL]
}

/** Map the dialog answer (or null when none could be asked) to an action. */
export function resolveAdoptionChoice(
  answer: string | null,
  candidateNames: readonly string[],
): AdoptionChoice {
  if (answer === null) return { kind: 'decline' }
  if (candidateNames.length <= 1) {
    const only = candidateNames[0] ?? ''
    if (answer === ADOPT_LABEL) return { kind: 'adopt', project: only }
    if (answer === LOAD_ONLY_LABEL) return { kind: 'load-only' }
    return { kind: 'decline' }
  }
  const picked = candidateNames.slice(0, 3).find(name => name === answer)
  return picked ? { kind: 'adopt', project: picked } : { kind: 'decline' }
}
