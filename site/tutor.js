import { sprite } from './sprites.js'

async function request(path, data) {
  const response = await fetch(path, {
    ...(data && {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)}),
    signal: AbortSignal.timeout(60000),
  })
  if (!response.ok) throw new Error(String(response.status))
  return response.json()
}

const status = request('/info').catch(() => null)
let selected
function hasRecommendations(info) {
  return info?.checker === 'real' && info.tutor === 'llm'
}

function bindRecommendation(btn, feedback, student, find, openRecommendation) {
  const label = btn.textContent
  btn.onclick = async () => {
    btn.disabled = true
    btn.textContent = 'Подбираю…'
    feedback.textContent = ''
    const origin = location.hash
    try {
      const recommendation = await request('/recommend/' + student, {})
      if (!find(recommendation.task_id)) throw new Error('Нет задачи в каталоге')
      if (btn.isConnected && location.hash === origin) openRecommendation(recommendation)
    } catch {
      feedback.textContent = 'Не удалось подобрать задачу. Попробуй ещё раз или выбери её в каталоге.'
    } finally {
      btn.textContent = label
      btn.disabled = false
    }
  }
}

export async function connect(student, find, openRecommendation) {
  if (!hasRecommendations(await status)) return
  const btn = document.querySelector('#random')
  btn.textContent = 'Подбери мне задачу'
  bindRecommendation(btn, document.querySelector('#recommend-feedback'), student, find, openRecommendation)
}

export function enableNextRecommendation(root, student, find, openRecommendation) {
  if (!root.isConnected || root.dataset.personalized) return
  root.dataset.personalized = 'true'
  const btn = root.querySelector('button')
  btn.textContent = 'Подобрать следующую задачу'
  bindRecommendation(btn, root.querySelector('[role="status"]'), student, find, openRecommendation)
  root.hidden = false
}

export async function restoreNextRecommendation(root, student, taskId, find, openRecommendation) {
  if (!hasRecommendations(await status) || !root.isConnected || root.dataset.personalized) return
  const data = await request('/profile/' + student).catch(() => null)
  if (data?.solved_task_ids.includes(taskId)) {
    enableNextRecommendation(root, student, find, openRecommendation)
  }
}

export function showRecommendation(root, task, recommendation) {
  if (!recommendation || recommendation.task_id !== task.id || !recommendation.reason) return
  root.querySelector('.recommendation-reason').textContent = recommendation.reason
  const names = {
    AssertionError: 'ответ расходится с ожидаемым',
    SyntaxError: 'ошибка синтаксиса',
    IndentationError: 'ошибка отступов',
    NameError: 'неизвестное имя',
    TypeError: 'операция с неподходящим типом',
    Timeout: 'код выполняется слишком долго',
  }
  const errors = Array.isArray(recommendation.typical_errors) ? recommendation.typical_errors : []
  const details = root.querySelector('.recommendation-errors')
  details.hidden = !errors.length
  if (errors.length) {
    details.textContent = 'Частые ошибки в профиле — ' + errors.map(error => names[error] || error).join(', ')
  }
  root.hidden = false
}

export async function profile(student, target) {
  const info = await status
  if (!info?.memory || !target) return
  try {
    const data = await request('/profile/' + student)
    target.textContent = 'С репетитором решено ' + data.solved_task_ids.length +
      (data.weak_topics.length ? '. Стоит повторить — ' + data.weak_topics.join(', ') : '')
  } catch { target.textContent = 'Профиль репетитора пока недоступен.' }
}

export async function mountTutor(root, student, task, getCode, solved) {
  const info = await status
  if (!root.isConnected || info?.tutor !== 'llm') return
  const canCheck = info.checker === 'real' && info.checker_runner === 'docker'
  root.innerHTML = `<div class="mentor-title">${sprite('snake')}<strong>Спроси Питончика</strong></div>
    <div role="log" class="dialogue"></div>
    <form><input required maxlength="2000" autocomplete="off" aria-label="Вопрос репетитору" placeholder="Например, как работает range?"><button aria-label="Отправить">↑</button></form>
    ${canCheck ? '<button class="review">Проверить код с репетитором ↗</button>' : ''}
    <small>Вопросы${canCheck ? ' и код по кнопке разбора' : ''} отправляются в GigaChat.</small>`
  const log = root.querySelector('.dialogue'), input = root.querySelector('input')
  function say(text, cls) {
    const p = document.createElement('p')
    p.className = cls
    p.textContent = text
    log.append(p)
    log.scrollTop = log.scrollHeight
    return p
  }
  async function send(review) {
    const code = review ? getCode() : null
    const message = review ? 'Проверь моё решение и объясни результат.' : input.value.trim()
    if (!message || input.disabled) return
    if (review && (!code.trim() || code.length > 10000)) return say('Нужно от 1 до 10 000 символов кода.', 'assistant')
    if (!review) input.value = ''
    const controls = root.querySelectorAll('input,button')
    controls.forEach(c => c.disabled = true)
    say(message, 'student')
    const pending = say(review ? 'Запускаю тесты…' : 'Думаю…', 'assistant')
    try {
      if (selected !== task.id) {
        await request('/session/' + student + '/task', {task_id:task.id})
        selected = task.id
      }
      const result = await request('/chat', {student_id:student, task_id:task.id, message, code})
      pending.remove()
      const v = result.verdict
      if (v) {
        if (v.passed) { solved(); selected = null }
        const count = v.tests_passed == null ? '' : ' · ' + v.tests_passed + ' из ' + v.tests_total
        say('Docker · ' + (v.passed ? 'Решено' : v.error_type || 'Ошибка') + count, 'result')
      }
      if (result.analysis?.summary) say(result.analysis.summary, 'assistant')
      say(result.reply, 'assistant')
      if (result.errors?.length) say('Часть агентов не ответила. Повтори запрос позже.', 'result')
    } catch {
      selected = null
      pending.textContent = 'Не удалось получить ответ. Проверь подключение к API и повтори запрос.'
      if (!review) input.value = message
    } finally {
      controls.forEach(c => c.disabled = false)
    }
  }
  root.querySelector('form').onsubmit = e => { e.preventDefault(); send(false) }
  if (canCheck) root.querySelector('.review').onclick = () => send(true)
}
