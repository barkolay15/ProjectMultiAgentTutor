import {connect, enableNextRecommendation, mountTutor, profile, restoreNextRecommendation, showRecommendation} from './tutor.js'
import '@fontsource-variable/golos-text'
import '@fontsource-variable/jetbrains-mono'
import '@fontsource/press-start-2p/latin.css'
import './styles.css'
import './tasks.js'
import { sprite } from './sprites.js'
import {
  createElement, ArrowRight, ArrowUp, ArrowLeft, ArrowUpRight, ChevronDown, ChevronRight,
  Search, Bookmark, Check, X, Menu, Volume2, VolumeX, SlidersHorizontal, Dices,
  RotateCcw, Lightbulb, Play, LoaderCircle, Square, CircleCheck, CircleX, BookOpen,
} from 'lucide'
import { guide } from './guide.js'

const $ = selector => document.querySelector(selector)
const icon = (shape, size = 20) => createElement(shape, {
  width: size, height: size, 'stroke-width': 2, 'aria-hidden': 'true',
}).outerHTML
const escapeHTML = text => String(text).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;')
const tasks = window.TASKS
const topicIcons = { 'Все темы': 'star', 'Списки': 'apple', 'Строки': 'book', 'Числа': 'coin', 'Словари': 'folder', 'Множества': 'gem' }
const avatars = { cat: 'Кот', alien: 'Пришелец', ghost: 'Привидение', mushroom: 'Гриб' }
const modal = $('dialog')
const storeKey = 'pitonchik-v1'
const state = { name:'Гость', avatar:'cat', sound:false, solved:[], saved:[], drafts:{}, last:null }
try { Object.assign(state, JSON.parse(localStorage.getItem(storeKey))) } catch {}
function save() {
  try { localStorage.setItem(storeKey, JSON.stringify(state)) }
  catch { $('#storage-warning').hidden = false }
}
let topic = 'Все темы', limit = 10, savedOnly = false, solvedOnly = false
let active = null, editor = null, worker = null, timer = null, soundContext = null
let lastScroll = 0
const isSolved = task => state.solved.includes(task.id)
const isSaved = task => state.saved.includes(task.id)
const indexOf = task => String(tasks.indexOf(task) + 1).padStart(2, '0')
const normalize = str => str.toLowerCase().replaceAll('ё', 'е')
const findTask = id => tasks.find(t => t.id === id)
const playShape = '<svg aria-hidden="true" width="17" height="18" viewBox="0 0 16 18"><path fill="currentColor" d="M1 0h3v2h3v2h3v2h3v2h2v2h-2v2h-3v2H7v2H4v2H1Z"/></svg>'

function tone(notes = [523, 784]) {
  if (!state.sound || !window.AudioContext) return
  soundContext ||= new AudioContext()
  soundContext.resume()
  notes.forEach((hz, i) => {
    const wave = soundContext.createOscillator(), gain = soundContext.createGain()
    const time = soundContext.currentTime + 0.075 * i
    wave.type = 'square'
    wave.frequency.value = hz
    gain.gain.setValueAtTime(0.035, time)
    gain.gain.exponentialRampToValueAtTime(0.0001, time + 0.12)
    wave.connect(gain).connect(soundContext.destination)
    wave.start(time)
    wave.stop(time + 0.13)
  })
}

function updateHeader() {
  $('#sound').innerHTML = icon(state.sound ? Volume2 : VolumeX, 22)
  $('#sound').title = state.sound ? 'Выключить звук' : 'Включить звук'
  $('#sound').setAttribute('aria-label', $('#sound').title)
  $('#sound').setAttribute('aria-pressed', state.sound)
  $('#user').innerHTML = `<span class="avatar">${sprite(state.avatar)}</span><span class="name">${escapeHTML(state.name)}</span>${icon(ChevronDown, 16)}`
  $('#start').innerHTML = playShape + (state.last || state.solved.length ? 'Продолжить' : 'Начать решать')
}

$('#mascot').innerHTML = sprite('snake')
const favicon = document.createElement('link')
favicon.rel = 'icon'
favicon.href = 'data:image/svg+xml,' + encodeURIComponent(sprite('snake').replace('<svg', '<svg xmlns="http://www.w3.org/2000/svg"'))
document.head.append(favicon)
$('#menu').innerHTML = icon(Menu,24)
$('#close').innerHTML = icon(X,24)
$('#sound').onclick = () => {
  state.sound = !state.sound
  updateHeader()
  save()
  tone()
}
$('#up').innerHTML += icon(ArrowUp,16)
$('#random').insertAdjacentHTML('afterbegin', icon(Dices,23))
$('#searchbar').insertAdjacentHTML('afterbegin', icon(Search,19))
$('.picker').insertAdjacentHTML('afterbegin', icon(SlidersHorizontal,18))
$('.picker').insertAdjacentHTML('beforeend', icon(ChevronDown,16))
$('#saved').innerHTML = icon(Bookmark)
$('#more').innerHTML += icon(ChevronDown,18)
$('header').insertAdjacentHTML('afterend','<div id="storage-warning" hidden>Браузер заблокировал сохранение. Скопируй код перед выходом.</div>')
updateHeader()

function levelLabel(t) {
  const count = ['Легко', 'Средне', 'Сложно'].indexOf(t.level) + 1
  return `<span class="level level-${count}"><i aria-hidden="true"><b></b><b></b><b></b></i>${t.level}</span>`
}

function bookmark(t) {
  const text = isSaved(t) ? 'Убрать из закладок' : 'В закладки'
  return `<button class="mark icon-btn" aria-pressed="${isSaved(t)}" data-mark="${t.id}" title="${text}" aria-label="${text} · ${t.title}">${icon(Bookmark,20)}</button>`
}

function showRows() {
  const q = normalize($('#query').value.trim())
  const level = $('#difficulty').value
  const filtered = tasks.filter(t =>
    (topic === 'Все темы' || t.topic === topic) && (!level || t.level === level) &&
    (!savedOnly || isSaved(t)) && (!solvedOnly || isSolved(t)) &&
    (!q || normalize([t.title, t.topic, t.starter, indexOf(t)].join(' ')).includes(q)))
  $('#count').textContent = filtered.length
  $('#saved').setAttribute('aria-pressed', savedOnly)
  $('#difficulty').parentElement.classList.toggle('selected', !!level)
  $('#topics').innerHTML = Object.entries(topicIcons).map(([name, asset]) =>
    `<button data-topic="${name}" aria-pressed="${name === topic}">${sprite(asset)}${name}</button>`).join('') +
    (solvedOnly ? `<button id="unsolve-filter">Решённые ${icon(X,16)}</button>` : '')
  $('#task-list').innerHTML = filtered.slice(0, limit).map(t => `
    <article class="row">
      <a href="#task/${t.id}">
        <span class="index">${isSolved(t) ? icon(CircleCheck, 22) : indexOf(t)}</span>
        <span class="task-title">${t.title}</span><span class="topic">${t.topic}</span>
        ${levelLabel(t)}<span class="to-task">${icon(ArrowRight,21)}</span>
      </a>${bookmark(t)}
    </article>`).join('') || `<div class="empty">
      ${sprite('ghost')}
      <h3>${savedOnly && !state.saved.length ? 'В закладках пока пусто' : 'Задач с такими условиями нет'}</h3>
      <button class="outline" id="clear">Показать все задачи</button>
    </div>`
  $('#more').hidden = filtered.length <= limit
}

function filterChanged() {
  limit = 10
  showRows()
}
function clearFilters() {
  topic = 'Все темы'
  savedOnly = solvedOnly = false
  $('#query').value = $('#difficulty').value = ''
  filterChanged()
}
$('#query').oninput = filterChanged
$('#difficulty').onchange = filterChanged
$('#topics').onclick = e => {
  const button = e.target.closest('button')
  if (!button) return
  if (button.dataset.topic) topic = button.dataset.topic
  else solvedOnly = false
  filterChanged()
  $('#topics [aria-pressed=true]').focus({ preventScroll:true })
}
$('#saved').onclick = () => {
  savedOnly = !savedOnly
  filterChanged()
}
$('#more').onclick = () => { limit += 10; showRows() }
$('#start').onclick = () => {
  const last = findTask(state.last)
  const next = last && !isSolved(last) ? last : tasks.find(t => !isSolved(t)) || tasks[0]
  location.hash = 'task/' + next.id
}
$('#random').onclick = () => {
  const remaining = tasks.filter(t => !isSolved(t) && t.id !== state.last)
  const pool = remaining.length ? remaining : tasks
  location.hash = 'task/' + pool[Math.floor(Math.random()*pool.length)].id
}

if (!state.student) {
  state.student = 'web-' + crypto.randomUUID()
  save()
}
let recommendation
function openRecommendation(result) {
  if (active?.id === result.task_id) {
    const box = $('#recommendation')
    showRecommendation(box, active, result)
    box.focus()
    return
  }
  recommendation = result
  location.hash = 'task/' + result.task_id
}
connect(state.student, findTask, openRecommendation)

function openPanel(type) {
  const titles = { guide:'Шпаргалка', progress:'Мой прогресс', profile:'Мой профиль', menu:'Меню', reset:'Сбросить код?', about:'О тренажёре' }
  $('#modal-heading').textContent = titles[type]
  const body = $('#modal-content')
  modal.dataset.type = type
  if (type === 'guide') {
    body.innerHTML = guide.map(([title,desc,code], i) => `
      <details ${i === 0 ? 'open' : ''}>
        <summary>${title}${icon(ChevronDown,18)}</summary>
        <p>${desc}</p><pre>${escapeHTML(code)}</pre>
      </details>`).join('')
  }
  if (type === 'menu') {
    body.innerHTML = '<a href="#tasks">Задачи</a><button data-panel="guide">Шпаргалка</button><button data-panel="progress">Мой прогресс</button><button data-panel="profile">Мой профиль</button>'
  }
  if (type === 'about') {
    body.innerHTML = `<p>Питончик — тренажёр по Python для тех, кто уже знаком с переменными и циклами. Две задачи взяты из примеров нашего репетитора, ещё 40 мы адаптировали из набора MBPP.</p>
      <p>У каждой задачи есть несколько проверок. Если ответ отличается от ожидаемого, ты увидишь входные данные и оба результата. Подсказки можно открывать по одной.</p>
      <p>Python работает в браузере. Здесь же хранятся твои черновики, закладки и прогресс.</p>
      <a class="source" href="https://github.com/barkolay15/ProjectMultiAgentTutor" target="_blank" rel="noopener">Проект на GitHub ${icon(ArrowUpRight,16)}</a>`
  }
  if (type === 'progress') {
    body.innerHTML = `<div class="total">${sprite('star')} Решено ${state.solved.length} из ${tasks.length}</div>` +
      Object.keys(topicIcons).slice(1).map(name => {
        const group = tasks.filter(t => t.topic === name)
        const n = group.filter(isSolved).length
        return `<div class="topic-stat"><span>${sprite(topicIcons[name])}${name}</span>${n} из ${group.length}</div>
          <progress value="${n}" max="${group.length}"></progress>`
      }).join('') + `<p class="muted">Прогресс сохранён в этом браузере.</p><p id="remote-progress"></p>
        <button class="solid" id="see-progress">${state.solved.length ? 'Решённые задачи' : 'К задачам'} ${icon(ArrowRight)}</button>`
  }
  if (type === 'progress') profile(state.student, $('#remote-progress'))
  if (type === 'reset') {
    body.innerHTML = '<p>В редакторе снова появится заготовка функции. Твой черновик сотрётся.</p><div class="confirm"><button class="outline" id="cancel">Отмена</button><button class="solid" id="confirm">Сбросить</button></div>'
  }
  if (type === 'profile') {
    body.innerHTML = `<form id="personal">
      <label for="username">Как тебя зовут?</label><input id="username" placeholder="Гость" maxlength="24" autocomplete="nickname">
      <fieldset><legend>Аватар</legend>
      ${Object.entries(avatars).map(([key, name]) => `<label class="avatar"><input type="radio" name="avatar" aria-label="${name}" value="${key}" ${state.avatar === key ? 'checked':''}>${sprite(key)}</label>`).join('')}
      </fieldset>
      <button class="solid">Сохранить</button></form>
      <button class="link-row" id="see-saved">${icon(Bookmark,18)} Мои закладки <span>${state.saved.length}</span>${icon(ChevronRight,18)}</button>`
    $('#username').value = state.name === 'Гость' ? '' : state.name
    $('#personal').onsubmit = e => {
      e.preventDefault()
      state.name = $('#username').value.trim() || 'Гость'
      state.avatar = new FormData(e.target).get('avatar')
      save()
      updateHeader()
      modal.close()
    }
  }
  if (!modal.open) modal.showModal()
  modal.scrollTop = 0
}

$('#close').onclick = () => modal.close()
modal.onclick = e => {
  if (e.target !== modal) return
  const box = modal.getBoundingClientRect()
  if (e.clientX < box.left || e.clientX > box.right || e.clientY < box.top || e.clientY > box.bottom) modal.close()
}
document.addEventListener('click', e => {
  const button = e.target.closest('button, a')
  if (!button) return
  const {panel, mark} = button.dataset
  if (panel) openPanel(panel)
  if (button.matches('dialog a')) modal.close()
  if (mark) {
    const task = findTask(mark)
    if (isSaved(task)) state.saved = state.saved.filter(id => id !== mark)
    else { state.saved.push(mark); tone([830]) }
    save()
    if (active) button.outerHTML = bookmark(task)
    else showRows()
  }
  if (button.id === 'clear') clearFilters()
  if (button.id === 'cancel') modal.close()
  if (button.id === 'confirm') {
    stopWorker()
    editor.dispatch({changes: { from:0, to:editor.state.doc.length, insert:active.starter }})
    $('#output').replaceChildren()
    modal.close()
    editor.focus()
  }
  if (['see-saved','see-progress'].includes(button.id)) {
    modal.close()
    clearFilters()
    savedOnly = button.id === 'see-saved'
    solvedOnly = !savedOnly && !!state.solved.length
    showRows()
    location.hash = 'tasks'
    if (!active) $('#tasks').scrollIntoView()
  }
})

function stopWorker() {
  clearTimeout(timer)
  worker?.terminate()
  worker = null
  if ($('#run')) $('#run').innerHTML = icon(Play,17) + 'Проверить'
}

function showError(message) {
  stopWorker()
  $('#output').innerHTML = `<p class="error">${escapeHTML(message)}</p>`
}

function showReport(task, data) {
  stopWorker()
  if (data.error) return showError(data.error)
  const passed = data.results.filter(test => test.passed).length
  const won = passed === task.tests.length
  if (won && !isSolved(task)) {
    state.solved.push(task.id)
    save()
  }
  tone(won ? [523,659,784,1046] : [392,330])
  $('#output').innerHTML = `<h3 class="${won ? 'win' : ''}">${won ? sprite('star') : ''}Прошло проверок: ${passed} из ${data.results.length}</h3>
    ${data.results.map(test => `<div class="test ${test.passed ? 'pass' : 'fail'}">
      ${icon(test.passed ? CircleCheck : CircleX,18)}
      <div><code>${escapeHTML(test.call)}</code>
      ${test.passed ? '' : test.error ? `<p>${escapeHTML(test.error)}</p>` :
      `<p>Ожидалось <code>${escapeHTML(test.expected)}</code>, получилось <code>${escapeHTML(test.actual)}</code></p>`}</div>
    </div>`).join('')}`
  if (won) {
    $('#task-state').innerHTML = icon(CircleCheck,18) + 'Решено'
    $('#next-recommendation').hidden = false
  }
}

function checkCode() {
  if (worker) { stopWorker(); $('#output').textContent = 'Проверка остановлена.'; return }
  if (!editor) return
  const code = editor.state.doc.toString()
  const task = active
  $('#run').innerHTML = icon(Square,16) + 'Остановить'
  $('#output').innerHTML = `<div class="loading">${icon(LoaderCircle,18)} Загружаю Python…</div>`
  const current = new Worker('/checker.js')
  worker = current
  timer = setTimeout(() => showError('Python долго загружается. Попробуй ещё раз.'), 45000)
  current.onerror = () => showError('Не удалось запустить Python. Обнови страницу.')
  current.onmessage = ({ data }) => {
    if (worker !== current) return
    if (data.type === 'ready') {
      $('#output').innerHTML = `<div class="loading">${icon(LoaderCircle,18)} Проверяю код…</div>`
      clearTimeout(timer)
      timer = setTimeout(() => showError('Прошло 5 секунд. Проверь, есть ли выход из цикла.'), 5000)
      current.postMessage({code, tests: task.tests})
    } else if (data.type === 'error') showError(data.message)
    else if (data.type === 'result') showReport(task, data)
  }
}

async function openTask(task) {
  const name = task.starter.split('def ')[1].split(':')[0]
  const [call, expected] = task.tests[0].slice(7).split(/\s*==\s*/)
  $('#solve').innerHTML = `<div class="trail">
      <a href="#tasks" id="back">${icon(ArrowLeft,18)} Все задачи</a>
      <button data-panel="guide">${icon(BookOpen,17)}Шпаргалка</button>
    </div>
    <div class="workspace">
      <div class="problem">
        <div class="problem-meta">${sprite(topicIcons[task.topic])} ${task.topic} ${levelLabel(task)} ${bookmark(task)}</div>
        <h1>${task.title}</h1>
        <div id="task-state">${isSolved(task) ? icon(CircleCheck,18) + 'Решено' : ''}</div>
        <section id="next-recommendation" ${isSolved(task) ? '' : 'hidden'}>
          <button type="button" class="solid">Следующая задача</button>
          <p role="status"></p>
        </section>
        <aside id="recommendation" aria-label="Почему эта задача" tabindex="-1" hidden>
          <strong>Почему эта задача</strong>
          <p class="recommendation-reason"></p>
          <small class="recommendation-errors" hidden></small>
        </aside>
        <p>${escapeHTML(task.text).replace(name, `<code>${name}</code>`)}</p>
        <h3>Пример</h3>
        <pre class="example">${escapeHTML(call)}<br><span>→</span> ${escapeHTML(expected)}</pre>
        <div id="hints"></div>
        <button id="hint" class="outline">${icon(Lightbulb,19)}Подсказка</button>
        <section id="mentor"></section>
      </div>
      <div class="coding">
        <div class="editor-frame">
          <div class="file"><span>solution.py</span>
            <button data-panel="reset" title="Вернуть заготовку" aria-label="Вернуть заготовку">${icon(RotateCcw,17)}</button>
          </div>
          <div id="editor"></div>
          <div class="run-bar"><span>${navigator.platform.includes('Mac') ? '⌘' : 'Ctrl'} + Enter</span>
            <button disabled id="run" class="solid">${icon(Play,17)}Проверить</button>
          </div>
        </div>
        <div id="output" aria-live="polite"></div>
      </div>
    </div>`
  const reason = $('#recommendation')
  showRecommendation(reason, task, recommendation)
  if (!reason.hidden) reason.focus({preventScroll:true})
  recommendation = undefined
  const nextRecommendation = $('#next-recommendation')
  nextRecommendation.querySelector('button').onclick = () => {
    const next = tasks.find(item => !isSolved(item))
    location.hash = next ? 'task/' + next.id : 'tasks'
  }
  restoreNextRecommendation(nextRecommendation, state.student, task.id, findTask, openRecommendation)
  let hint = 0
  $('#hint').onclick = () => {
    $('#hints').insertAdjacentHTML('beforeend', `<p>${escapeHTML(task.hints[hint++])}</p>`)
    tone([660,880])
    if (hint >= task.hints.length) $('#hint').hidden = true
    else $('#hint').innerHTML = icon(Lightbulb,19) + 'Ещё подсказка'
  }
  const mount = $('#editor')
  const {createEditor} = await import('./editor.js')
  if (!mount.isConnected) return
  editor = createEditor(mount, state.drafts[task.id] ?? task.starter, code => {
    if (worker) stopWorker()
    $('#output').replaceChildren()
    state.drafts[task.id] = code
    save()
  })
  $('#run').disabled = false
  $('#run').onclick = checkCode
  mountTutor($('#mentor'), state.student, task, () => editor.state.doc.toString(), () => {
    if (!isSolved(task)) { state.solved.push(task.id); save() }
    if (nextRecommendation.isConnected) {
      $('#task-state').innerHTML = icon(CircleCheck,18) + 'Решено'
      enableNextRecommendation(nextRecommendation, state.student, findTask, openRecommendation)
    }
  })
}

history.scrollRestoration = 'manual'
function route() {
  const task = findTask(location.hash.replace(/^#task\//,''))
  const fromTask = !!active
  if (task && !fromTask) lastScroll = window.scrollY
  stopWorker()
  editor?.destroy()
  editor = null
  active = task
  $('#home').hidden = !!task
  $('#solve').hidden = !task
  $('footer').hidden = !!task
  modal.close()
  updateHeader()
  if (task) {
    document.title = task.title + ' · Питончик'
    state.last = task.id
    save()
    tone()
    openTask(task)
    window.scrollTo(0,0)
  } else {
    document.title = 'Питончик · Задачи по Python'
    $('#solve').replaceChildren()
    showRows()
    if (location.hash === '#tasks') $('#tasks').scrollIntoView()
    else window.scrollTo(0, fromTask && !location.hash ? lastScroll : 0)
  }
}
window.addEventListener('hashchange', route)
document.addEventListener('keydown', e => {
  if (modal.open) return
  if (active && (e.ctrlKey || e.metaKey) && e.key === 'Enter') {
    e.preventDefault()
    if (!worker) checkCode()
  } else if (!active && e.key === '/' && e.target !== $('#query') && !e.ctrlKey && !e.metaKey) {
    e.preventDefault()
    $('#query').focus()
  }
})
route()
