applyTexts()
document.title = t('login_title')
document.getElementById('login').addEventListener('submit', async (e) => {
  e.preventDefault()
  const err = document.getElementById('err')
  err.textContent = ''
  const res = await fetch('/login', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ username: e.target.username.value, password: e.target.password.value }),
  })
  if (res.ok) location.href = '/'
  else err.textContent = (await res.json().catch(() => ({}))).error || t('login_failed')
})
