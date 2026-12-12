// Route identity: what counts as "the same route" across runs.
//
// The sweep stores its evidence under a de-parameterised key (`/threads/:threadId`)
// because the live URL holds a seeded id that changes every run. The same helper
// strips query strings from recorded URLs so a token in `?objective=…` does not
// create a new row.

/**
 * Replace seeded parameter values in a path with their route keys.
 *
 * Values are matched literally (they are ids read from this run) and longest
 * first, so `/history/:documentId/:attemptId` cannot lose its second parameter to
 * a document id that happens to be a prefix.
 *
 * @param {string} pathname
 * @param {Record<string, string|null|undefined>} [params]
 * @returns {string}
 */
export function routeKey(pathname, params = {}) {
  let key = String(pathname ?? '') || '/'
  const replacements = Object.entries(params)
    .filter(([, value]) => typeof value === 'string' && value.length > 0)
    .sort((left, right) => right[1].length - left[1].length)
  for (const [name, value] of replacements) {
    key = key.split(`/${value}`).join(`/:${name}`)
  }
  return key || '/'
}

/**
 * Drop the query string and fragment from a URL or path.
 *
 * Query strings carry ids and tokens; the failure row has to be comparable
 * between runs.
 *
 * @param {string} url
 * @returns {string}
 */
export function stripQuery(url) {
  return String(url ?? '').split('#')[0].split('?')[0]
}

/**
 * Replace id-shaped segments that no manifest parameter claimed.
 *
 * A click can navigate to a resource this run just created (a new thread, a new
 * document); its id is not in `params` and would otherwise make two runs differ.
 * A segment has to look like an id (8+ characters, at least one digit, or a long
 * hex string) so words such as `settings` or `analysis` survive.
 *
 * @param {string} path
 * @returns {string}
 */
export function genericIdSegments(path) {
  return String(path ?? '')
    .split('/')
    .map((segment) => {
      if (segment.startsWith(':')) return segment
      const looksLikeId = (/^[A-Za-z0-9_-]{8,}$/.test(segment) && /\d/.test(segment))
        || /^[0-9a-f]{16,}$/i.test(segment)
      return looksLikeId ? ':id' : segment
    })
    .join('/')
}

/**
 * Route paths registered in `frontend/src/routes/app-routes.tsx`.
 *
 * Used as a guard: the manifest must cover every registered path, so a new page
 * cannot be shipped without the sweep noticing it. Parsing the route table is a
 * static read; nothing is executed.
 *
 * @param {string} source
 * @returns {string[]} normalised paths, index route as `/`
 */
export function registeredRoutePaths(source) {
  const paths = new Set()
  const pattern = /\{\s*(index:\s*true|path:\s*'([^']*)')/g
  let match = pattern.exec(source)
  while (match) {
    if (match[1].startsWith('index')) paths.add('/')
    else {
      const value = match[2] ?? ''
      paths.add(value === '' ? '/' : value.startsWith('/') ? value : `/${value}`)
    }
    match = pattern.exec(source)
  }
  return [...paths]
}
