// Runs before the page is first drawn: an Inbox address gets the Inbox layout at once (app.js sets it again later),
// so the page does not jump from the main layout to the Inbox one on refresh.
if (/^#\/(inbox|calls|media|tools)(\/|$)/.test(location.hash)) document.body.classList.add('chat-mode')
