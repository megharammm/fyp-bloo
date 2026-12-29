(() => {
  const el = id => document.getElementById(id);
  const root = document.documentElement;
  const narrow = matchMedia('(max-width: 760px)');
  function store(key, value) {
    try {
      if (value === null) localStorage.removeItem(key);
      else localStorage.setItem(key, value);
      return true;
    } catch {
      el('storage-note').textContent = 'Browser storage unavailable. Changes won’t be saved.';
      return false;
    }
  }
  el('theme').value = root.dataset.theme || 'system';
  el('theme').onchange = e => {
    root.dataset.theme = e.target.value;
    store('bloo.theme', e.target.value);
  };

  function drawer(open) {
    root.classList.toggle('drawer', open && narrow.matches);
    el('workspace').inert = open && narrow.matches;
    if (!narrow.matches) {
      root.classList.toggle('compact', !open);
      store('bloo.compact', open ? 'no' : 'yes');
    }
    el(open ? 'close-side' : 'open-side').focus();
  }
  el('open-side').onclick = () => drawer(true);
  el('close-side').onclick = el('shade').onclick = () => drawer(false);
  narrow.onchange = () => {
    root.classList.remove('drawer');
    el('workspace').inert = false;
  };
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && root.classList.contains('drawer') && !el('edit-chat').open) drawer(false);
  });
  for (const link of document.querySelectorAll('#sidebar nav a')) {
    if (link.pathname === location.pathname && link.pathname !== '/') link.setAttribute('aria-current', 'page');
  }
  const prefix = 'bloo.thread.';
  const selected = new URLSearchParams(location.search).get('chat');
  const chats = [];
  try {
    for (const key of Object.keys(localStorage)) {
      if (!key.startsWith(prefix)) continue;
      try {
        const chat = JSON.parse(localStorage.getItem(key));
        if (key === prefix + chat.id && typeof chat.title === 'string' &&
            Array.isArray(chat.turns) && chat.turns.every(t =>
              typeof t?.question === 'string' && typeof t.answer === 'string' &&
              Array.isArray(t.citations) && t.citations.every(c => c && typeof c === 'object')
            )) chats.push(chat);
      } catch { /* Ignore an unreadable entry without losing other conversations. */ }
    }
  } catch {
    el('storage-note').textContent = 'Browser history unavailable';
  }
  let active = chats.find(c => c.id === selected);
  function showHistory() {
    const list = el('history');
    list.replaceChildren();
    const query = el('search-chats').value.trim().toLowerCase();
    chats.sort((a,b) => b.updated - a.updated);
    for (const chat of chats) {
      if (query && !chat.title.toLowerCase().includes(query) &&
          !chat.turns.some(t => `${t.question} ${t.answer}`.toLowerCase().includes(query))) continue;
      const row = document.createElement('div');
      const link = document.createElement('a');
      link.href = '/?chat=' + encodeURIComponent(chat.id);
      link.textContent = link.title = chat.title;
      if (chat === active) link.setAttribute('aria-current', 'page');
      const actions = document.createElement('button');
      actions.textContent = '•••';
      actions.setAttribute('aria-label', 'Manage ' + chat.title);
      actions.onclick = () => edit(chat);
      row.append(link, actions);
      list.append(row);
    }
    if (!list.childElementCount) {
      const info = document.createElement('small');
      info.textContent = query ? 'No matching chats' : 'Your chats will appear here.';
      list.append(info);
    }
    if (active) el('page-title').textContent = active.title;
  }
  el('search-chats').oninput = showHistory;
  const dialog = el('edit-chat');
  el('cancel-edit').onclick = () => dialog.close();
  function edit(chat) {
    const name = el('chat-name');
    name.value = chat.title;
    name.required = true;
    name.hidden = el('delete-chat').hidden = false;
    el('delete-note').hidden = true;
    el('edit-title').textContent = 'Rename chat';
    el('save-edit').textContent = 'Save';
    el('delete-chat').onclick = () => {
      name.required = false;
      name.hidden = el('delete-chat').hidden = true;
      el('delete-note').hidden = false;
      el('edit-title').textContent = 'Delete chat?';
      el('save-edit').textContent = 'Delete';
      el('cancel-edit').focus();
    };
    el('edit-form').onsubmit = event => {
      event.preventDefault();
      if (name.hidden) {
        if (!store(prefix + chat.id, null)) return;
        if (active === chat) return location.replace('/');
        chats.splice(chats.indexOf(chat), 1);
      } else {
        if (!name.value.trim()) return name.focus();
        chat.title = name.value.trim();
        store(prefix + chat.id, JSON.stringify(chat));
      }
      dialog.close();
      showHistory();
    };
    dialog.showModal();
    name.select();
  }
  showHistory();
  if (!el('chat')) return;
  if (active) {
    el('chat').classList.remove('start');
    for (const turn of active.turns) restoreTurn(turn);
    scrollDown();
  }
  window.saveTurn = turn => {
    if (!active) {
      const id = crypto.randomUUID?.() || String(Date.now());
      active = { id, title: turn.question.slice(0, 72), turns: [] };
      chats.push(active);
    }
    active.updated = Date.now();
    active.turns.push(turn);
    if (store(prefix + active.id, JSON.stringify(active))) {
      history.replaceState(null, '', '/?chat=' + encodeURIComponent(active.id));
    }
    el('search-chats').value = '';
    showHistory();
  };
})();
