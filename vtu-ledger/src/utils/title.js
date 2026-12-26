/** Show a message as the browser tab's title while the user is on another tab; the page title returns with them. */
export function announceInTitle(message) {
  if (!document.hidden) return;
  const title = document.title;
  document.title = message;
  document.addEventListener('visibilitychange', () => { if (document.title === message) document.title = title; }, { once: true });
}
