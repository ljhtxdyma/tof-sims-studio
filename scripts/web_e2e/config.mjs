import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export const REPO_ROOT = fileURLToPath(new URL('../../', import.meta.url));

export function parseConfig(argv = process.argv.slice(2), env = process.env) {
  const values = {
    'base-url': env.TOF_WEB_BASE_URL || 'http://127.0.0.1:8765',
    raw: env.TOF_WEB_RAW || '',
    'depth-raw': env.TOF_WEB_DEPTH_RAW || '',
    'output-dir': env.TOF_WEB_OUTPUT_DIR || resolve(REPO_ROOT, '.validation/web_e2e'),
    'browser-executable': env.TOF_WEB_BROWSER_EXECUTABLE || '',
    channel: env.TOF_WEB_BROWSER_CHANNEL || 'msedge',
    cases: env.TOF_WEB_CASES || 'shell,edge,surface,depth,report,calibration',
    timeout: env.TOF_WEB_TIMEOUT || '300000',
    'format-dir': env.TOF_WEB_FORMAT_DIR || '',
    'llm-mode': env.TOF_WEB_LLM_MODE || 'offline',
    'llm-action': env.TOF_WEB_LLM_ACTION || 'both',
  };
  let headed = false;
  let help = false;
  for (let index = 0; index < argv.length; index += 1) {
    const argument = argv[index];
    if (argument === '--headed') { headed = true; continue; }
    if (argument === '--help' || argument === '-h') { help = true; continue; }
    const key = argument.replace(/^--/, '');
    if (!argument.startsWith('--') || !Object.hasOwn(values, key)) {
      throw new Error(`Unknown argument: ${argument}. See --help.`);
    }
    if (!argv[index + 1] || argv[index + 1].startsWith('--')) {
      throw new Error(`Missing value for ${argument}`);
    }
    values[key] = argv[++index];
  }
  const url = new URL(values['base-url']);
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) {
    throw new Error('--base-url must be an HTTP(S) URL without credentials');
  }
  if ((url.pathname !== '/' && url.pathname !== '') || url.search || url.hash) {
    throw new Error('--base-url must be a server origin, without a path, query, or fragment');
  }
  const timeout = Number(values.timeout);
  if (!Number.isSafeInteger(timeout) || timeout < 1000) {
    throw new Error('--timeout must be an integer of at least 1000 milliseconds');
  }
  const cases = values.cases.split(',').map((name) => name.trim()).filter(Boolean);
  const allowed = ['shell', 'edge', 'surface', 'depth', 'report', 'calibration', 'responsive', 'interactions', 'formats', 'llm', 'llm_actions', 'llm_failure', 'curation', 'multivariate', 'candidate_review', 'spectral_tools', 'subspectra', 'session_integrity'];
  if (!cases.length || cases.some((name) => !allowed.includes(name))) {
    throw new Error(`--cases must contain one or more of: ${allowed.join(',')}`);
  }
  if (!['offline', 'live'].includes(values['llm-mode'])) throw new Error('--llm-mode must be offline or live');
  if (!['both', 'locate', 'match'].includes(values['llm-action'])) throw new Error('--llm-action must be both, locate, or match');
  return {
    baseURL: url.origin,
    raw: values.raw ? resolve(values.raw) : null,
    depthRaw: values['depth-raw'] ? resolve(values['depth-raw']) : null,
    outputDir: resolve(values['output-dir']),
    executablePath: values['browser-executable'] ? resolve(values['browser-executable']) : null,
    channel: values.channel,
    formatDir: values['format-dir'] ? resolve(values['format-dir']) : null,
    llmMode: values['llm-mode'],
    llmAction: values['llm-action'],
    timeout, headed, help,
    cases: [...new Set(cases)],
  };
}

export const HELP = `TOF-SIMS Studio Web regression suite

Run against a dedicated local server; this suite replaces its active dataset.
By default it generates small deterministic PHI RAW fixtures. No vendor data is needed.

  npm ci
  python -m tof_sims_studio serve --port 8765 --no-browser
  npm run test:web:e2e -- --base-url http://127.0.0.1:8765

Options (environment variable equivalents use TOF_WEB_):
  --base-url URL              Server origin (BASE_URL)
  --raw PATH                  Surface RAW; omitted => generated fixture (RAW)
  --depth-raw PATH            Depth RAW; omitted => generated fixture (DEPTH_RAW)
  --output-dir PATH           JSON, trace, screenshots and fixtures (OUTPUT_DIR)
  --browser-executable PATH   Installed Chromium-family executable (BROWSER_EXECUTABLE)
  --channel NAME              Playwright channel, default msedge (BROWSER_CHANNEL)
  --cases LIST                shell,edge,surface,depth,report,calibration (CASES)
  --timeout MILLISECONDS      Per long operation, default 300000 (TIMEOUT)
  --headed                    Display the browser

Extended audits (opt in with --cases responsive,interactions,formats,llm):
  --cases session_integrity  Session recovery, native two-page focus, and view retries
  --format-dir PATH           Directory containing generated format manifest.json (FORMAT_DIR)
  --llm-mode offline|live     Offline UI fault injection, or actual configured LLM (LLM_MODE)
  --llm-action both|locate|match  Select a live llm_actions interaction (LLM_ACTION)

Cancellation deliberately injects stalled job transport and SSE failure to exercise
the real UI and polling fallback deterministically. Other workflows use real APIs.
Session integrity also labels its injected lifecycle events, missing snapshots,
identity mismatch and failed/cancelled view jobs separately from real recovery.
Evidence from generated fixtures verifies integration, not vendor scientific parity.
`;
