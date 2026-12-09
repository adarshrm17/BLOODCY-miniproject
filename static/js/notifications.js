(function () {
  const POLL_INTERVAL_MS = 10000;
  let pollTimer = null;
  let inFlight = false;
  let initialized = false;
  let currentItems = [];
  const seenIds = new Set();
  const poppedToastIds = new Set();
  const deletingIds = new Set();

  function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    if (meta && meta.getAttribute('content')) return meta.getAttribute('content');
    const root = document.getElementById('notif-bell-root');
    return root ? root.getAttribute('data-csrf-token') || '' : '';
  }

  async function refreshCsrfToken() {
    try {
      const res = await fetch('/api/auth/csrf', { credentials: 'same-origin' });
      if (!res.ok) return '';
      const d = await res.json();
      if (d.success && d.csrf_token) {
        const meta = document.querySelector('meta[name="csrf-token"]');
        if (meta) meta.setAttribute('content', d.csrf_token);
        const root = document.getElementById('notif-bell-root');
        if (root) root.setAttribute('data-csrf-token', d.csrf_token);
        return d.csrf_token;
      }
    } catch (e) {}
    return '';
  }

  async function csrfFetch(url, options) {
    const opts = Object.assign({ credentials: 'same-origin' }, options || {});
    opts.headers = Object.assign({}, opts.headers || {}, { 'X-CSRFToken': getCsrfToken() });
    let res = await fetch(url, opts);
    if (res.status === 403) {
      const fresh = await refreshCsrfToken();
      if (fresh) {
        opts.headers = Object.assign({}, opts.headers, { 'X-CSRFToken': fresh });
        res = await fetch(url, opts);
      }
    }
    return res;
  }

  function escapeHtml(str) {
    return String(str || '').replace(/[&<>"']/g, function (s) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[s];
    });
  }

  function priorityBadge(priority) {
    if (priority === 'URGENT') {
      return '<span class="inline-flex px-1.5 py-0.5 rounded bg-blood-red-tint text-on-blood-red-tint font-label text-[10px] font-semibold">URGENT</span>';
    }
    if (priority === 'IMPORTANT') {
      return '<span class="inline-flex px-1.5 py-0.5 rounded bg-warning-tint text-on-warning-tint font-label text-[10px] font-semibold">IMPORTANT</span>';
    }
    return '<span class="inline-flex px-1.5 py-0.5 rounded bg-surface-subtle text-on-surface-muted font-label text-[10px] font-medium">NORMAL</span>';
  }

  function updateBadge(count) {
    const badge = document.getElementById('notif-unread-badge');
    const ddCount = document.getElementById('notif-dropdown-count');
    if (badge) {
      if (count > 0) {
        badge.textContent = count > 99 ? '99+' : String(count);
        badge.classList.remove('hidden');
      } else {
        badge.textContent = '0';
        badge.classList.add('hidden');
      }
    }
    if (ddCount) {
      ddCount.textContent = count > 0 ? '(' + count + ' unread)' : '';
    }
  }

  function showToast(notif) {
    if (!notif || poppedToastIds.has(notif.id)) return;
    poppedToastIds.add(notif.id);
    const container = document.getElementById('notif-toast-container');
    if (!container) return;
    const toast = document.createElement('div');
    toast.className = 'pointer-events-auto bg-surface border border-outline-subtle shadow-lg rounded-md p-3.5 flex items-start gap-2.5';
    toast.innerHTML =
      '<span class="material-symbols-outlined text-[18px] text-primary mt-0.5" aria-hidden="true">notifications_active</span>' +
      '<div class="min-w-0 flex-1">' +
        '<div class="flex items-center gap-1.5">' + priorityBadge(notif.priority) +
        '<span class="font-label text-xs font-semibold text-on-surface truncate">' + escapeHtml(notif.title) + '</span></div>' +
        '<p class="font-body text-xs text-on-surface-muted mt-0.5 line-clamp-2">' + escapeHtml(notif.message) + '</p>' +
      '</div>';
    container.appendChild(toast);
    setTimeout(function () {
      if (toast.parentNode) toast.parentNode.removeChild(toast);
    }, 4500);
  }

  function renderDropdown(items) {
    currentItems = items || [];
    const list = document.getElementById('notif-dropdown-list');
    if (!list) return;
    if (currentItems.length === 0) {
      list.innerHTML = '<div class="px-4 py-8 text-center text-sm text-on-surface-muted">You are all caught up. No notifications yet.</div>';
      return;
    }
    list.innerHTML = currentItems.map(function (n) {
      const rowBg = n.is_read ? 'bg-surface' : 'bg-primary-tint/30';
      const dot = n.is_read ? '' : '<span class="w-2 h-2 rounded-full bg-blood-red shrink-0 mt-1.5" aria-label="Unread"></span>';
      return '<div data-notif-row="' + n.id + '" class="px-4 py-3 hover:bg-surface-subtle transition-colors flex items-start gap-2 ' + rowBg + '">' +
        '<button type="button" data-notif-id="' + n.id + '" data-nav="' + escapeHtml(n.navigation_target || '') + '" ' +
          'onclick="window.BloodcyNotifications.openItem(' + n.id + ', this.dataset.nav)" ' +
          'class="flex-1 min-w-0 text-left flex items-start gap-2.5">' +
          dot +
          '<div class="min-w-0 flex-1">' +
            '<div class="flex items-center justify-between gap-2">' +
              '<span class="font-label text-xs font-semibold text-on-surface truncate">' + escapeHtml(n.title) + '</span>' +
              priorityBadge(n.priority) +
            '</div>' +
            '<p class="font-body text-xs text-on-surface-muted mt-1 line-clamp-2">' + escapeHtml(n.message) + '</p>' +
            '<div class="flex items-center justify-between mt-1.5 text-[11px] text-on-surface-muted">' +
              '<span>' + escapeHtml(n.category) + '</span>' +
              '<span>' + escapeHtml((n.created_at || '').slice(0, 16)) + '</span>' +
            '</div>' +
          '</div>' +
        '</button>' +
        '<button type="button" data-delete-notif="' + n.id + '" ' +
          'onclick="event.stopPropagation(); window.BloodcyNotifications.deleteItem(' + n.id + ', this)" ' +
          'aria-label="Delete notification" title="Delete notification" ' +
          'class="notif-delete-btn w-6 h-6 rounded flex items-center justify-center text-on-surface-muted hover:text-blood-red hover:bg-blood-red-tint/60 shrink-0 transition-colors">' +
          '<span class="material-symbols-outlined text-[16px]" aria-hidden="true">close</span>' +
        '</button>' +
      '</div>';
    }).join('');
  }

  async function fetchNotifications() {
    if (inFlight) return;
    if (document.visibilityState === 'hidden') return;
    inFlight = true;
    try {
      const res = await fetch('/api/notifications?per_page=8', { credentials: 'same-origin' });
      if (!res.ok) return;
      const data = await res.json();
      if (!data.success) return;
      updateBadge(data.unread_count || 0);
      const items = data.notifications || [];
      renderDropdown(items);
      if (!initialized) {
        items.forEach(function (n) { seenIds.add(n.id); });
        initialized = true;
      } else {
        items.forEach(function (n) {
          if (!seenIds.has(n.id)) {
            seenIds.add(n.id);
            if (!n.is_read) showToast(n);
          }
        });
      }
    } catch (e) {
      // Gracefully ignore transient network errors during background polling
    } finally {
      inFlight = false;
    }
  }

  async function markRead(id) {
    try {
      const res = await csrfFetch('/api/notifications/' + id + '/read', { method: 'POST' });
      if (res.ok) {
        const d = await res.json();
        if (typeof d.unread_count === 'number') updateBadge(d.unread_count);
      }
    } catch (e) {}
  }

  async function openItem(id, navTarget) {
    await markRead(id);
    if (navTarget && (navTarget.startsWith('/') || navTarget.startsWith('#'))) {
      window.location.href = navTarget;
    } else {
      fetchNotifications();
    }
  }

  async function markAllRead() {
    try {
      const res = await csrfFetch('/api/notifications/read-all', { method: 'POST' });
      if (res.ok) {
        updateBadge(0);
        fetchNotifications();
      }
    } catch (e) {}
  }

  async function deleteItem(id, btnEl) {
    if (deletingIds.has(id)) return;
    deletingIds.add(id);
    if (btnEl) btnEl.disabled = true;
    try {
      const res = await csrfFetch('/api/notifications/' + id, { method: 'DELETE' });
      const data = await res.json().catch(function () { return {}; });
      if (res.ok && data.success) {
        if (typeof data.unread_count === 'number') updateBadge(data.unread_count);
        renderDropdown(currentItems.filter(function (item) { return item.id !== id; }));
      } else if (btnEl) {
        btnEl.disabled = false;
      }
    } catch (e) {
      if (btnEl) btnEl.disabled = false;
    } finally {
      deletingIds.delete(id);
    }
  }

  function closeDropdown() {
    const dd = document.getElementById('notif-dropdown');
    const btn = document.getElementById('notif-bell-btn');
    if (dd) dd.classList.add('hidden');
    if (btn) btn.setAttribute('aria-expanded', 'false');
  }

  function toggleDropdown() {
    const dd = document.getElementById('notif-dropdown');
    const btn = document.getElementById('notif-bell-btn');
    if (!dd || !btn) return;
    const isHidden = dd.classList.contains('hidden');
    if (isHidden) {
      dd.classList.remove('hidden');
      btn.setAttribute('aria-expanded', 'true');
      fetchNotifications();
    } else {
      closeDropdown();
    }
  }

  function startPolling() {
    if (pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(function () {
      if (document.visibilityState === 'visible') {
        fetchNotifications();
      }
    }, POLL_INTERVAL_MS);
  }

  document.addEventListener('click', function (e) {
    const root = document.getElementById('notif-bell-root');
    if (root && !root.contains(e.target)) {
      closeDropdown();
    }
  });

  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') closeDropdown();
  });

  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'visible') {
      fetchNotifications();
    }
  });

  document.addEventListener('DOMContentLoaded', function () {
    if (document.getElementById('notif-bell-root')) {
      fetchNotifications();
      startPolling();
    }
  });

  window.BloodcyNotifications = {
    toggleDropdown: toggleDropdown,
    markAllRead: markAllRead,
    openItem: openItem,
    deleteItem: deleteItem,
    refresh: fetchNotifications
  };
})();
