/**
 * The question about programs that a project's own files start.
 *
 * The server refuses a launch that would start programs the user has not
 * allowed for the project (orchestrator/project_programs.py). lib/api.js then
 * calls askToAllow(), and launches again if the answer is yes.
 *
 * ProjectProgramsHost (components/ProjectProgramsSheet.jsx) is mounted once
 * in App.jsx and shows the dialog. This module is its store, so lib/api.js
 * does not have to import a component.
 */

const _queue = []; // { id, project, programs, answer, resolve }; the first is on screen
let _seq = 0;
const _listeners = new Set();
const _notify = () => { for (const l of _listeners) l(_queue[0] || null); };

/**
 * Ask about `programs` ([{ key, title, detail, file }]) of a project. Resolves
 * to true once they are allowed, to false if the user cancels (or no host is
 * mounted). Launches of the same project share one dialog: each of them then
 * tries again, and asks about what is still missing.
 */
export function askToAllow({ project, programs }) {
  if (_listeners.size === 0) return Promise.resolve(false);
  let request = _queue.find((r) => r.project === project);
  if (!request) {
    request = { id: ++_seq, project, programs };
    request.answer = new Promise((resolve) => { request.resolve = resolve; });
    _queue.push(request);
    _notify();
  }
  return request.answer;
}

/** Host side: the answer to the dialog on screen. */
export function answerPrograms(allowed) {
  _queue.shift()?.resolve(allowed);
  _notify();
}

/** Host side. The listener gets the current request (or null) right away
 *  and on every change. Returns the unsubscribe function. */
export function subscribeProjectPrograms(listener) {
  _listeners.add(listener);
  listener(_queue[0] || null);
  return () => { _listeners.delete(listener); };
}
