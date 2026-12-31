/* Offline Slack archive viewer. Data comes from data/meta.js and data/ch/<id>.js (built by viewer_builder.py). */
(() => {
  'use strict';

  const META = window.SA_META;
  const EMOJI = window.EMOJI || {};
  const CHUNK = 120;            // messages rendered per batch while scrolling
  const MAX_ROWS = CHUNK * 4;   // most messages kept on the page at once
  const GROUP_SECONDS = 300;    // consecutive messages from one person within 5 min are grouped
  const SEARCH_LIMIT = 500;

  const $ = (sel, el = document) => el.querySelector(sel);
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const unent = s => s.replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&');
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode etc. */ } },
  };

  if (!META || !META.channels.length) {
    document.body.innerHTML = '<div class="empty-state">' + (META ? 'No messages have been archived yet.' : 'No archive data found.') + '<br>Open Slack Archiver, click <b>Update archive</b>, then reload this page.</div>';
    return;
  }

  const USERS = META.users;
  const CHANNELS = META.channels;
  const CH = Object.fromEntries(CHANNELS.map(c => [c.id, c]));
  const ME = META.me;

  // ------------------------------------------------------------------ names, avatars, dates

  const userName = id => (USERS[id] && USERS[id].n) || id || 'unknown';

  function chLabel(c) {
    if (c.type === 'dm') return c.du === ME ? userName(c.du) + ' (you)' : userName(c.du);
    if (c.type === 'group_dm') return (c.mu || []).map(userName).join(', ') || c.name;
    return c.name;
  }

  function hue(s) {
    let h = 0;
    for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
    return h % 360;
  }
  function initials(name) {
    const parts = String(name).replace(/[^\p{L}\p{N} ]/gu, ' ').trim().split(/\s+/);
    return ((parts[0] || '?')[0] + (parts.length > 1 ? parts[parts.length - 1][0] : '')).toUpperCase();
  }
  function initialsAvatar(name, key, cls = '') {
    return `<span class="avatar ${cls}" style="background:hsl(${hue(key || name)} 45% 45%)">${esc(initials(name))}</span>`;
  }
  function avatarHTML(src, name, key, cls = '') {
    if (src && src.startsWith('e:')) {
      return `<span class="avatar emoji-av ${cls}"><span class="emoji">${EMOJI[src.slice(2)] || '🤖'}</span></span>`;
    }
    if (src) {
      return `<img class="avatar ${cls}" src="${esc(src)}" alt="" loading="lazy" data-name="${esc(name)}" data-key="${esc(key || name)}" onerror="SA.avatarFail(this)">`;
    }
    return initialsAvatar(name, key, cls);
  }
  const userAvatar = (id, cls) => avatarHTML(USERS[id] && USERS[id].a, userName(id), id, cls);

  function author(m) {
    if (m.bn) return { name: m.bn, avatar: avatarHTML(m.bi, m.bn, m.bn) };
    return { name: userName(m.u), avatar: userAvatar(m.u) };
  }

  const dtTime = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' });
  const dtFull = new Intl.DateTimeFormat(undefined, { dateStyle: 'full', timeStyle: 'short' });
  const dtShort = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' });
  const dtMonthYear = new Intl.DateTimeFormat(undefined, { month: 'short', year: 'numeric' });
  const dtDay = new Intl.DateTimeFormat(undefined, { weekday: 'long', month: 'long', day: 'numeric' });
  const dtDayYear = new Intl.DateTimeFormat(undefined, { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' });
  const toDate = ts => new Date(parseFloat(ts) * 1000);
  const dayKey = ts => { const d = toDate(ts); return d.getFullYear() * 10000 + d.getMonth() * 100 + d.getDate(); };

  function dayLabel(ts) {
    const d = toDate(ts);
    const today = new Date();
    const yesterday = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1);
    if (d.toDateString() === today.toDateString()) return 'Today';
    if (d.toDateString() === yesterday.toDateString()) return 'Yesterday';
    return (d.getFullYear() === today.getFullYear() ? dtDay : dtDayYear).format(d);
  }
  function relDate(ts) {
    const d = toDate(ts);
    return dayLabel(ts) === 'Today' ? 'today at ' + dtTime.format(d) : dtShort.format(d);
  }

  // ------------------------------------------------------------------ Slack mrkdwn -> HTML

  function emojiHTML(name, tone) {
    const ch = EMOJI[name];
    if (!ch) return null;
    return `<span class="emoji" title=":${esc(name)}:">${ch}${tone && EMOJI[tone] ? EMOJI[tone] : ''}</span>`;
  }

  function special(inner) {
    // <@U123|name>, <#C123|channel>, <!here>, <!subteam^S1|@team>, <!date^...|fallback>, <url|label>
    const bar = inner.indexOf('|');
    const head = bar < 0 ? inner : inner.slice(0, bar);
    const label = bar < 0 ? '' : inner.slice(bar + 1);
    if (head[0] === '@') {
      const id = head.slice(1);
      return `<span class="mention${id === ME ? ' me' : ''}">@${esc(USERS[id] ? userName(id) : unent(label) || id)}</span>`;
    }
    if (head[0] === '#') {
      const id = head.slice(1);
      const name = CH[id] ? CH[id].name : unent(label) || id;
      return CH[id] ? `<a class="mention" href="#/c/${id}">#${esc(name)}</a>` : `<span class="mention">#${esc(name)}</span>`;
    }
    if (head[0] === '!') {
      const cmd = head.slice(1);
      if (/^(here|channel|everyone)$/.test(cmd)) return `<span class="mention me">@${cmd}</span>`;
      if (cmd.startsWith('subteam^')) return `<span class="mention">${esc(unent(label) || '@group')}</span>`;
      if (cmd.startsWith('date^')) {
        const ts = cmd.split('^')[1];
        return esc(unent(label) || (ts ? dtFull.format(new Date(ts * 1000)) : ''));
      }
      return esc(unent(label || cmd));
    }
    const url = unent(head);
    const text = unent(label) || url.replace(/^mailto:/, '');
    if (/^(https?:|mailto:|tel:)/i.test(url)) return `<a href="${esc(url)}" target="_blank" rel="noopener">${esc(text)}</a>`;
    return esc(text);
  }

  // Inside code, Slack still wraps links/mentions in <...>; show them as plain text.
  const plainSpecial = inner => {
    const bar = inner.indexOf('|');
    const head = bar < 0 ? inner : inner.slice(0, bar);
    const label = bar < 0 ? '' : inner.slice(bar + 1);
    if (head[0] === '@') return '@' + (USERS[head.slice(1)] ? userName(head.slice(1)) : label || head.slice(1));
    if (head[0] === '#') return '#' + (CH[head.slice(1)] ? CH[head.slice(1)].name : label || head.slice(1));
    if (head[0] === '!') return label || '@' + head.slice(1).split('^')[0];
    return label || head;
  };
  const stripSpecials = s => s.replace(/<([^<>\n]+)>/g, (_, inner) => plainSpecial(inner));

  function quoteBlocks(html) {
    const lines = html.split('\n');
    const out = [];
    let quote = null;
    for (let i = 0; i < lines.length; i++) {
      let line = lines[i];
      if (line.startsWith('&gt;&gt;&gt;')) {             // >>> quotes the rest of the message
        out.push('<blockquote>' + [line.slice(12).replace(/^ /, ''), ...lines.slice(i + 1)].join('\n') + '</blockquote>');
        quote = null;
        break;
      }
      if (line.startsWith('&gt;')) {
        line = line.slice(4).replace(/^ /, '');
        if (quote) quote.push(line); else out.push(quote = [line]);
      } else {
        quote = null;
        out.push(line);
      }
    }
    return out.map(x => Array.isArray(x) ? '<blockquote>' + x.join('\n') + '</blockquote>' : x).join('\n')
      .replace(/<\/blockquote>\n/g, '</blockquote>');
  }

  function fmt(text) {
    if (!text) return '';
    const held = [];
    const hold = h => '\u0000' + (held.push(h) - 1) + '\u0000';
    let t = text;
    t = t.replace(/```([\s\S]*?)```/g, (_, code) => hold('<pre>' + esc(unent(stripSpecials(code)).replace(/^\n/, '')) + '</pre>'));
    t = t.replace(/`([^`\n]+)`/g, (_, code) => hold('<code>' + esc(unent(stripSpecials(code))) + '</code>'));
    t = t.replace(/<([^<>\n]+)>/g, (_, inner) => hold(special(inner)));
    t = esc(unent(t));
    t = quoteBlocks(t);
    const L = '(^|[\\s(\\[{>"\\u0000/-])';
    const R = '(?=$|[\\s).,!?:;\\]}"\'<\\u0000/-])';
    t = t.replace(new RegExp(L + '\\*(?![\\s*])([^*\\n]*?[^\\s*])\\*' + R, 'g'), '$1<b>$2</b>');
    t = t.replace(new RegExp(L + '_(?![\\s_])([^_\\n]*?[^\\s_])_' + R, 'g'), '$1<i>$2</i>');
    t = t.replace(new RegExp(L + '~(?![\\s~])([^~\\n]*?[^\\s~])~' + R, 'g'), '$1<s>$2</s>');
    t = t.replace(/:([a-z0-9_+'-]+):(?::(skin-tone-[2-6]):)?/g, (m, name, tone) => emojiHTML(name, tone) || m);
    t = t.replace(/\n/g, '<br>');
    return t.replace(/\u0000(\d+)\u0000/g, (_, i) => held[i]);
  }

  // A message that is only emoji is shown large, like Slack.
  const isJumbo = t => !!t && t.length < 200 &&
    /^(\s*:[a-z0-9_+'-]+:(:skin-tone-[2-6]:)?\s*){1,23}$/.test(t) &&
    t.match(/:([a-z0-9_+'-]+):/g).every(x => x.includes('skin-tone') || EMOJI[x.slice(1, -1)]);

  // ------------------------------------------------------------------ message pieces

  const SYSTEM = new Set(['channel_join', 'channel_leave', 'channel_topic', 'channel_purpose', 'channel_name',
    'channel_archive', 'channel_unarchive', 'channel_convert_to_public', 'channel_convert_to_private', 'group_join',
    'group_leave', 'bot_add', 'bot_remove', 'pinned_item', 'unpinned_item', 'joiner_notification_for_inviter',
    'tombstone', 'channel_tab_added', 'huddle_thread']);

  function fmtSize(n) {
    if (!n) return '';
    const u = ['B', 'KB', 'MB', 'GB'];
    let i = 0;
    while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
    return (i ? n.toFixed(1) : n) + ' ' + u[i];
  }

  function fileIcon(f) {
    const n = (f.n || '').toLowerCase();
    const m = f.m || '';
    if (f.k === 'email') return ['✉', '#2c7be5'];
    if (m.includes('pdf') || n.endsWith('.pdf')) return ['PDF', '#e01e5a'];
    if (m.includes('word') || /\.docx?$/.test(n)) return ['DOC', '#2b579a'];
    if (m.includes('sheet') || m.includes('excel') || /\.(xlsx?|csv)$/.test(n)) return ['XLS', '#217346'];
    if (m.includes('presentation') || /\.pptx?$/.test(n)) return ['PPT', '#d24726'];
    if (m.startsWith('image/')) return ['IMG', '#9b59b6'];
    if (m.startsWith('video/')) return ['VID', '#e67e22'];
    if (m.includes('zip') || /\.(zip|rar|7z)$/.test(n)) return ['ZIP', '#7f8c8d'];
    return ['FILE', '#6c757d'];
  }

  function fileHTML(f) {
    if (!f) return '';
    if (f.k === 'image') {
      const scale = Math.min(1, 360 / f.w, 360 / f.h);
      const w = Math.max(40, Math.round(f.w * scale));
      const h = Math.max(40, Math.round(f.h * scale));
      return `<a class="img-link" href="${f.p}" target="_blank" data-lightbox="${f.p}" data-name="${esc(f.n)}">` +
        `<img src="${f.th}" width="${w}" height="${h}" style="width:${w}px;height:${h}px" loading="lazy" alt="${esc(f.n)}"></a>`;
    }
    if (f.k === 'video') return `<video controls preload="metadata" src="${f.p}" title="${esc(f.n)}"></video>`;
    if (f.k === 'audio') return `<audio controls preload="none" src="${f.p}" title="${esc(f.n)}"></audio>`;
    const [label, color] = fileIcon(f);
    const icon = `<span class="fi" style="background:${color}">${label}</span>`;
    if (f.k === 'email' && f.em) {
      const inner = `${icon}<span class="fmeta"><div class="fname">${esc(f.em.s)}</div>` +
        `<div class="fsub">${f.em.f ? 'From ' + esc(f.em.f) : 'Email'}</div><div class="fpv">${esc(f.em.pv)}</div></span>`;
      return f.p ? `<a class="file-card email-card" href="${f.p}" target="_blank">${inner}</a>`
                 : `<div class="file-card email-card missing">${inner}</div>`;
    }
    if (f.k === 'missing') {
      const inner = `${icon}<span class="fmeta"><div class="fname">${esc(f.n)}</div><div class="fsub">${esc(f.st || 'not available')}</div></span>`;
      return f.x ? `<a class="file-card missing" href="${esc(f.x)}" target="_blank" rel="noopener">${inner}</a>`
                 : `<div class="file-card missing">${inner}</div>`;
    }
    return `<a class="file-card" href="${f.p}" target="_blank">${icon}<span class="fmeta"><div class="fname">${esc(f.n)}</div>` +
      `<div class="fsub">${esc([f.pt, fmtSize(f.s)].filter(Boolean).join(' · '))}</div></span></a>`;
  }

  function attachmentHTML(a) {
    const color = a.color ? (a.color[0] === '#' ? a.color : '#' + a.color) : '';
    let h = a.pretext ? `<div class="att-pre">${fmt(a.pretext)}</div>` : '';
    let inner = '';
    if (a.author_name) inner += `<div class="att-author">${esc(a.author_name)}</div>`;
    if (a.title) {
      const link = a.title_link && /^https?:/i.test(a.title_link) ? a.title_link : '';
      inner += `<div class="att-title">${link ? `<a href="${esc(link)}" target="_blank" rel="noopener">${fmt(a.title)}</a>` : fmt(a.title)}</div>`;
    }
    if (a.text) inner += `<div>${fmt(a.text)}</div>`;
    if (a.fields && a.fields.length) {
      inner += '<div class="att-fields">' + a.fields.map(f =>
        `<div><div class="fl-t">${fmt(f.title || '')}</div><div>${fmt(f.value || '')}</div></div>`).join('') + '</div>';
    }
    if (!inner && a.fallback) inner = `<div>${fmt(a.fallback)}</div>`;
    const foot = [a.footer && fmt(a.footer), a.service_name && esc(a.service_name), a.ts && esc(dtShort.format(toDate(a.ts)))].filter(Boolean);
    if (foot.length) inner += `<div class="att-foot">${foot.join(' · ')}</div>`;
    if (!inner) return h;
    return h + `<div class="att"${color ? ` style="border-left-color:${esc(color)}"` : ''}>${inner}</div>`;
  }

  function blocksHTML(blocks) {
    return blocks.map(b => {
      if (b.y === 'h') return `<div class="blk-h">${fmt(b.t)}</div>`;
      if (b.y === 's') {
        const fields = (b.f || []).length ? '<div class="att-fields">' + b.f.map(f => `<div>${fmt(f)}</div>`).join('') + '</div>' : '';
        return `<div class="blk-s">${fmt(b.t)}${fields}</div>`;
      }
      if (b.y === 'c') return `<div class="blk-c">${b.t.map(fmt).join(' · ')}</div>`;
      if (b.y === 'd') return '<hr class="blk-d">';
      if (b.y === 'a') return '<div class="blk-a">' + b.t.map(t => `<span>${esc(t)}</span>`).join('') + '</div>';
      return '';
    }).join('');
  }

  function reactionsHTML(x) {
    return '<div class="reactions">' + x.map(([name, count, users]) => {
      const [base, tone] = name.split('::');
      const em = emojiHTML(base, tone);
      const who = (users || []).map(userName);
      const title = `${who.slice(0, 12).join(', ')}${who.length > 12 ? ` and ${who.length - 12} others` : ''} reacted with :${name}:`;
      return `<span class="react${(users || []).includes(ME) ? ' mine' : ''}" title="${esc(title)}">` +
        `${em || `<span class="rname">:${esc(base)}:</span>`}<span>${count}</span></span>`;
    }).join('') + '</div>';
  }

  function threadSummaryHTML(m) {
    const replies = m.r || [];
    const n = replies.length || m.rc || 0;
    if (!n) return '';
    const who = [...new Set(replies.length ? replies.map(r => r.u).filter(Boolean) : (m.ru || []))].slice(0, 4);
    const last = replies.length ? replies[replies.length - 1].ts : null;
    return `<button class="thread-sum" data-thread="${m.ts}">${who.map(id => userAvatar(id)).join('')}` +
      `<span class="link">${n} ${n === 1 ? 'reply' : 'replies'}</span>` +
      `${last ? `<span class="muted">Last reply ${esc(relDate(last))}</span>` : ''}</button>`;
  }

  function messageHTML(m, prev, opts = {}) {
    let html = '';
    if (!opts.noDays && (!prev || dayKey(prev.ts) !== dayKey(m.ts))) {
      html += `<div class="day"><span>${esc(dayLabel(m.ts))}</span></div>`;
    }
    const a = author(m);
    const sameAuthor = prev && (prev.u || prev.bn) === (m.u || m.bn) && prev.bn === m.bn;
    const cont = !opts.noGroup && prev && sameAuthor && dayKey(prev.ts) === dayKey(m.ts) &&
      parseFloat(m.ts) - parseFloat(prev.ts) < GROUP_SECONDS && !m.bc && !prev.bc && m.st !== 'tombstone';
    const d = toDate(m.ts);
    const time = `<time title="${esc(dtFull.format(d))}">${esc(dtTime.format(d))}</time>`;

    let body = '';
    if (!cont) {
      body += `<div class="meta"><span class="author">${esc(a.name)}</span>${m.app ? '<span class="app-badge">APP</span>' : ''}${time}</div>`;
    }
    if (m.bc && !opts.inThread) {
      const parent = view.data && findParent(view.data, m.bc);
      const snippet = parent ? plain(parent).slice(0, 80) : 'a thread';
      body += `<div class="bc-note">replied to a thread: <a data-thread="${m.bc}">${esc(snippet)}</a></div>`;
    }
    if (m.bc && opts.inThread) body += '<div class="bc-note">Also sent to the channel</div>';
    if (m.op && !opts.inThread) body += '<div class="bc-note">reply in a thread whose first message was deleted</div>';
    if (m.b && m.b.length) body += blocksHTML(m.b);
    else if (m.t) body += `<div class="text${SYSTEM.has(m.st) ? ' sys' : ''}${isJumbo(m.t) ? ' jumbo' : ''}">${fmt(m.t)}${m.e ? ' <span class="edited">(edited)</span>' : ''}</div>`;
    if (m.f) body += '<div class="files">' + m.f.map(fileHTML).join('') + '</div>';
    if (m.a) body += m.a.map(attachmentHTML).join('');
    if (m.x) body += reactionsHTML(m.x);
    if (!opts.inThread) body += threadSummaryHTML(m);

    return html + `<div class="msg${cont ? ' cont' : ''}" data-ts="${m.ts}">` +
      `<div class="gutter">${cont ? time : a.avatar}</div><div class="body">${body}</div></div>`;
  }

  // Plain text version of a message (search + snippets)
  function plain(m) {
    if (m._p !== undefined) return m._p;
    const parts = [m.t || ''];
    (m.b || []).forEach(b => parts.push(Array.isArray(b.t) ? b.t.join(' ') : b.t || '', ...(b.f || [])));
    (m.a || []).forEach(a => parts.push(a.pretext, a.author_name, a.title, a.text, ...(a.fields || []).map(f => `${f.title} ${f.value}`), (!a.text && !a.title) ? a.fallback : ''));
    (m.f || []).forEach(f => parts.push(f.n, f.em && f.em.s, f.em && f.em.pv));
    m._p = unent(stripSpecials(parts.filter(Boolean).join('\n'))).replace(/:([a-z0-9_+'-]+):/g, (x, n) => EMOJI[n] || x);
    return m._p;
  }

  // ------------------------------------------------------------------ data loading

  const loaded = {};
  const waiting = {};

  window.SA = {
    loaded(id, msgs) {
      msgs.forEach((m, i) => { m._i = i; });
      loaded[id] = { id, msgs };
      (waiting[id] || []).forEach(w => w.resolve(loaded[id]));
      delete waiting[id];
    },
    avatarFail(img) {
      img.outerHTML = initialsAvatar(img.dataset.name || '?', img.dataset.key, img.className.replace('avatar', '').trim());
    },
  };

  function loadChannel(id) {
    if (loaded[id]) return Promise.resolve(loaded[id]);
    return new Promise((resolve, reject) => {
      if (waiting[id]) { waiting[id].push({ resolve, reject }); return; }
      waiting[id] = [{ resolve, reject }];
      const s = document.createElement('script');
      s.src = `data/ch/${id}.js`;
      s.onerror = () => { (waiting[id] || []).forEach(w => w.reject(new Error('Could not load ' + id))); delete waiting[id]; };
      document.head.appendChild(s);
    });
  }

  function findIndex(msgs, ts) {
    const t = parseFloat(ts);
    let lo = 0, hi = msgs.length;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (parseFloat(msgs[mid].ts) < t) lo = mid + 1; else hi = mid; }
    return Math.min(lo, msgs.length - 1);
  }
  function findParent(data, ts) {
    const i = findIndex(data.msgs, ts);
    for (let j = Math.max(0, i - 3); j < Math.min(data.msgs.length, i + 4); j++) {
      if (data.msgs[j].ts === ts && !data.msgs[j].bc) return data.msgs[j];
    }
    return null;
  }

  // ------------------------------------------------------------------ sidebar

  function navItem(c) {
    let icon;
    if (c.type === 'dm') icon = userAvatar(c.du);
    else if (c.type === 'group_dm') icon = `<span class="ni-icon">${(c.mu || []).length + 1}</span>`;
    else icon = `<span class="ni-icon">${c.type === 'private' ? '🔒' : '#'}</span>`;
    return `<a class="nav-item${c.archived ? ' archived' : ''}" href="#/c/${c.id}" data-id="${c.id}" title="${esc(chLabel(c))} · ${c.count.toLocaleString()} messages">` +
      `${icon}<span class="ni-label">${esc(chLabel(c))}</span><span class="ni-count">${c.count.toLocaleString()}</span></a>`;
  }

  function renderSidebar() {
    $('#workspace-name').textContent = META.team || 'Slack Archive';
    const first = Math.min(...CHANNELS.map(c => c.first));
    const total = CHANNELS.reduce((s, c) => s + c.count, 0);
    $('#workspace-sub').textContent = `${total.toLocaleString()} messages · ${dtMonthYear.format(new Date(first * 1000))} – ${dtMonthYear.format(new Date(Math.max(...CHANNELS.map(c => c.last)) * 1000))}`;
    document.title = `${META.team || 'Slack'} · Archive`;

    const byName = (a, b) => chLabel(a).localeCompare(chLabel(b));
    const byRecent = (a, b) => b.last - a.last;
    const sections = [
      ['Channels', CHANNELS.filter(c => (c.type === 'public' || c.type === 'private') && !c.archived).sort(byName), true],
      ['Direct messages', CHANNELS.filter(c => c.type === 'dm').sort(byRecent), true],
      ['Group messages', CHANNELS.filter(c => c.type === 'group_dm').sort(byRecent), true],
      ['Archived channels', CHANNELS.filter(c => (c.type === 'public' || c.type === 'private') && c.archived).sort(byName), false],
    ];
    $('#nav-lists').innerHTML = sections.filter(s => s[1].length).map(([title, list, open]) => {
      const saved = store.get('sa-sec-' + title);
      const isOpen = saved === null ? open : saved === '1';
      return `<details class="nav-section" data-sec="${esc(title)}"${isOpen ? ' open' : ''}><summary>${esc(title)}</summary>${list.map(navItem).join('')}</details>`;
    }).join('');
    document.querySelectorAll('.nav-section').forEach(d => d.addEventListener('toggle', () => store.set('sa-sec-' + d.dataset.sec, d.open ? '1' : '0')));
  }

  function markActive(id) {
    document.querySelectorAll('.nav-item.active').forEach(a => a.classList.remove('active'));
    const a = document.querySelector(`.nav-item[data-id="${id}"]`);
    if (a) {
      a.classList.add('active');
      const sec = a.closest('details');
      if (sec && !sec.open) sec.open = true;
      a.scrollIntoView({ block: 'nearest' });
    }
  }

  // ------------------------------------------------------------------ channel view (windowed rendering)

  const scroller = $('#scroller');
  const list = $('#msg-list');
  const view = { id: null, data: null, start: 0, end: 0 };
  let turn = 0;  // goes up on every navigation, so a slow load can tell the reader has moved on

  function renderRange(from, to) {
    const msgs = view.data.msgs;
    let html = '';
    if (from === 0) html += introHTML(CH[view.id]);
    for (let i = from; i < to; i++) html += messageHTML(msgs[i], i > 0 ? msgs[i - 1] : null);
    return html;
  }

  function introHTML(c) {
    const label = chLabel(c);
    const what = c.type === 'dm' ? `This is the very beginning of your direct message history with <b>${esc(label)}</b>.`
      : c.type === 'group_dm' ? 'This is the very beginning of this group conversation.'
      : `This is the very beginning of the <b>#${esc(c.name)}</b> channel.`;
    return `<div class="intro"><h2>${c.type === 'dm' || c.type === 'group_dm' ? esc(label) : '#' + esc(c.name)}</h2><p>${what}${c.purpose ? ' ' + fmt(c.purpose) : ''}</p></div>`;
  }

  function setHeader(c) {
    const title = $('#ch-title');
    if (c.type === 'dm') title.innerHTML = userAvatar(c.du) + `<span>${esc(chLabel(c))}</span>`;
    else if (c.type === 'group_dm') title.innerHTML = `<span>${esc(chLabel(c))}</span>`;
    else title.innerHTML = `<span>${c.type === 'private' ? '🔒' : '#'}</span><span>${esc(c.name)}</span>${c.archived ? ' <span class="app-badge">ARCHIVED</span>' : ''}`;
    const sub = c.type === 'dm' ? (USERS[c.du] && USERS[c.du].t) : (c.topic || c.purpose);
    $('#ch-topic').innerHTML = sub ? fmt(sub) : '';
    $('#ch-stats').textContent = `${c.count.toLocaleString()} messages · since ${dtMonthYear.format(new Date(c.first * 1000))}`;
    const dj = $('#date-jump');
    const day = t => { const d = new Date(t * 1000); return new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10); };  // local, not UTC
    dj.min = day(c.first);
    dj.max = day(c.last);
    dj.value = '';
  }

  async function showChannel(id, focusTs) {
    const mine = turn;
    const c = CH[id];
    if (!c) return showChannel(defaultChannel());
    showMode('channel');
    if (view.id === id && !focusTs) { markActive(id); return; }
    if (view.id !== id) {
      closeThread(true);
      view.id = view.data = null;
      updateLatestBtn();
      list.innerHTML = '<div class="empty-state">Loading…</div>';
      setHeader(c);
      markActive(id);
    }
    const data = await loadChannel(id);
    if (mine !== turn) return;
    view.id = id;
    view.data = data;
    store.set('sa-last', id);
    const n = data.msgs.length;
    if (focusTs) {
      const i = findIndex(data.msgs, focusTs);
      view.start = Math.max(0, i - CHUNK / 2);
      view.end = Math.min(n, i + CHUNK / 2);
      list.innerHTML = renderRange(view.start, view.end);
      const el = list.querySelector(`.msg[data-ts="${CSS.escape(data.msgs[i].ts)}"]`);
      if (el) {
        el.scrollIntoView({ block: 'center' });
        if (data.msgs[i].ts === focusTs) flash(el);
      }
    } else {
      view.start = Math.max(0, n - CHUNK);
      view.end = n;
      list.innerHTML = renderRange(view.start, view.end);
      scroller.scrollTop = scroller.scrollHeight;
    }
    updateLatestBtn();
    // Fill the screen if the first batch is short
    requestAnimationFrame(onScroll);
  }

  function flash(el) {
    el.classList.remove('flash');
    void el.offsetWidth;
    el.classList.add('flash');
  }

  function prependMore() {
    if (view.start === 0) return;
    const from = Math.max(0, view.start - CHUNK);
    const before = scroller.scrollHeight;
    const top = scroller.scrollTop;
    // Each message is drawn knowing its predecessor, so the existing rows never need re-rendering.
    list.insertAdjacentHTML('afterbegin', renderRange(from, view.start));
    view.start = from;
    scroller.scrollTop = top + (scroller.scrollHeight - before);
    // Keep the page light: drop the batch furthest below the screen.
    if (view.end - view.start > MAX_ROWS) {
      removeRows('end', CHUNK);
      view.end -= CHUNK;
    }
  }

  function appendMore() {
    if (view.end >= view.data.msgs.length) return;
    const to = Math.min(view.data.msgs.length, view.end + CHUNK);
    list.insertAdjacentHTML('beforeend', renderRange(view.end, to));
    view.end = to;
    if (view.end - view.start > MAX_ROWS) {
      const before = scroller.scrollHeight;
      const top = scroller.scrollTop;
      removeRows('start', CHUNK);
      view.start += CHUNK;
      scroller.scrollTop = top - (before - scroller.scrollHeight);
    }
    updateLatestBtn();
  }

  // Remove `count` messages (plus their day dividers / the intro) from one end of the rendered list.
  function removeRows(side, count) {
    let removed = 0;
    if (side === 'start') {
      while (list.firstElementChild && removed < count) {
        const el = list.firstElementChild;
        if (el.classList.contains('msg')) removed++;
        el.remove();
      }
    } else {
      while (list.lastElementChild && removed < count) {
        const el = list.lastElementChild;
        if (el.classList.contains('msg')) removed++;
        el.remove();
        // a day divider belongs to the message after it, so drop it along with that message
        if (list.lastElementChild && list.lastElementChild.classList.contains('day')) list.lastElementChild.remove();
      }
    }
  }

  function updateLatestBtn() {
    const atEnd = view.data && view.end >= view.data.msgs.length &&
      scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 600;
    $('#latest-btn').hidden = !view.data || atEnd;
  }

  let scrollQueued = false;
  function onScroll() {
    if (scrollQueued || !view.data) return;
    scrollQueued = true;
    requestAnimationFrame(() => {
      scrollQueued = false;
      if (scroller.scrollTop < 800) prependMore();
      if (scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 800) appendMore();
      updateLatestBtn();
      updateDayFloat();
    });
  }

  // One floating date pill showing the day at the top of the screen (hidden when a real divider is right there).
  const dayFloat = $('#day-float');
  function updateDayFloat() {
    const box = scroller.getBoundingClientRect();
    const x = box.left + box.width / 2;
    const at = y => document.elementFromPoint(x, box.top + y);
    const nearDivider = [4, 20, 36].some(y => { const el = at(y); return el && el.closest('.day'); });
    const el = at(24);
    const msg = el && el.closest('.msg');
    if (!msg || nearDivider || scroller.scrollTop < 20) { dayFloat.hidden = true; return; }
    dayFloat.style.top = scroller.offsetTop + 8 + 'px';
    dayFloat.textContent = dayLabel(msg.dataset.ts);
    dayFloat.hidden = false;
  }
  scroller.addEventListener('scroll', onScroll, { passive: true });
  new ResizeObserver(onScroll).observe(scroller);  // thread panel opening/closing reflows the list

  $('#latest-btn').addEventListener('click', () => {
    if (view.end < view.data.msgs.length) {
      const n = view.data.msgs.length;
      view.start = Math.max(0, n - CHUNK);
      view.end = n;
      list.innerHTML = renderRange(view.start, view.end);
    }
    scroller.scrollTop = scroller.scrollHeight;
    updateLatestBtn();
  });

  $('#date-jump').addEventListener('change', e => {
    if (!e.target.value || !view.data) return;
    const [y, mo, d] = e.target.value.split('-').map(Number);
    const ts = String(new Date(y, mo - 1, d).getTime() / 1000);
    const i = findIndex(view.data.msgs, ts);
    location.hash = `#/c/${view.id}/m/${view.data.msgs[i].ts}`;
  });

  // ------------------------------------------------------------------ thread panel

  const threadEl = $('#thread');
  const threadBody = $('#thread-body');
  let threadOpen = null;

  async function openThread(id, parentTs, focusTs) {
    const data = await loadChannel(id);
    const parent = findParent(data, parentTs);
    if (!parent) return;
    threadOpen = { id, ts: parentTs };
    $('#thread-ch').textContent = CH[id].type === 'dm' || CH[id].type === 'group_dm' ? chLabel(CH[id]) : '#' + CH[id].name;
    const replies = parent.r || [];
    let html = messageHTML(parent, null, { inThread: true, noDays: true, noGroup: true });
    html += `<div class="thread-divider">${replies.length} ${replies.length === 1 ? 'reply' : 'replies'}</div>`;
    replies.forEach((r, i) => { html += messageHTML(r, i ? replies[i - 1] : null, { inThread: true, noDays: true }); });
    if (!replies.length && parent.rc) html += '<div class="empty-state">The replies to this thread were not archived.</div>';
    threadBody.innerHTML = html;
    threadEl.hidden = false;
    const target = focusTs && threadBody.querySelector(`.msg[data-ts="${CSS.escape(focusTs)}"]`);
    if (target) { target.scrollIntoView({ block: 'center' }); flash(target); } else threadBody.scrollTop = 0;
  }

  function closeThread(silent) {
    threadEl.hidden = true;
    threadOpen = null;
    if (!silent && view.id) history.replaceState(null, '', `#/c/${view.id}`);
  }
  $('#thread-close').addEventListener('click', () => closeThread());

  // ------------------------------------------------------------------ search

  const searchView = $('#search-view');
  const searchInput = $('#search');

  function parseQuery(q) {
    const terms = [], from = [], into = [];
    const re = /(from:|in:)?("([^"]*)"|\S+)/gi;
    let m;
    while ((m = re.exec(q))) {
      const val = (m[3] !== undefined ? m[3] : m[2]).toLowerCase().replace(/^[@#]/, '');
      if (!val) continue;
      if (m[1] && m[1].toLowerCase() === 'from:') from.push(val);
      else if (m[1]) into.push(val);
      else terms.push(val);
    }
    return { terms, from, into };
  }

  const reEsc = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  function highlight(text, terms) {
    if (!terms.length) return esc(text);
    const re = new RegExp('(' + terms.map(reEsc).join('|') + ')', 'gi');
    return text.split(re).map((part, i) => i % 2 ? `<mark>${esc(part)}</mark>` : esc(part)).join('');
  }
  function snippet(text, terms) {
    const lower = text.toLowerCase();
    const at = terms.length ? Math.max(0, lower.indexOf(terms[0])) : 0;
    const start = Math.max(0, at - 120);
    const s = (start ? '…' : '') + text.slice(start, start + 400) + (text.length > start + 400 ? '…' : '');
    return highlight(s, terms);
  }

  async function runSearch(q) {
    showMode('search');
    searchInput.value = q;
    const { terms, from, into } = parseQuery(q);
    if (!terms.length && !from.length) {
      searchView.innerHTML = '<div class="empty-state">Type something to search for.</div>';
      return;
    }
    const chans = CHANNELS.filter(c => !into.length || into.some(n => chLabel(c).toLowerCase().includes(n)));
    searchView.innerHTML = `<div class="empty-state">Searching ${chans.length} conversations…</div>`;
    const mine = turn;
    await Promise.all(chans.map(c => loadChannel(c.id).catch(() => null)));
    if (mine !== turn) return;

    const hits = [];
    let total = 0;
    const matchAuthor = m => !from.length || from.some(f => (m.bn || '').toLowerCase().includes(f) ||
      (USERS[m.u] && (USERS[m.u].n.toLowerCase().includes(f) || USERS[m.u].r.toLowerCase().includes(f))));
    const check = (c, m, parentTs) => {
      if (!matchAuthor(m)) return;
      const p = plain(m).toLowerCase();
      if (terms.every(t => p.includes(t))) {
        total++;
        hits.push({ c, m, parentTs });
      }
    };
    for (const c of chans) {
      const data = loaded[c.id];
      if (!data) continue;
      for (const m of data.msgs) {
        if (!m.bc && !m.op) check(c, m, null);
        if (m.op) check(c, m, m.ts);
        (m.r || []).forEach(r => check(c, r, m.ts));
      }
    }
    hits.sort((a, b) => parseFloat(b.m.ts) - parseFloat(a.m.ts));
    const shown = hits.slice(0, SEARCH_LIMIT);
    const head = `<div class="search-head"><h2>Results for “${esc(q)}”</h2><p>${total.toLocaleString()} ${total === 1 ? 'message' : 'messages'}` +
      `${total > SEARCH_LIMIT ? ` · showing the newest ${SEARCH_LIMIT}` : ''} · newest first</p></div>`;
    if (!shown.length) {
      searchView.innerHTML = head + '<div class="empty-state">No messages matched.</div>';
      return;
    }
    searchView.innerHTML = head + shown.map(({ c, m, parentTs }) => {
      const where = c.type === 'dm' || c.type === 'group_dm' ? chLabel(c) : '#' + c.name;
      const href = parentTs ? `#/c/${c.id}/t/${parentTs}/${m.ts}` : `#/c/${c.id}/m/${m.ts}`;
      return `<a class="result" href="${href}"><div class="r-where"><b>${esc(author(m).name)}</b> in ${esc(where)}` +
        `${parentTs ? ' (thread)' : ''} · ${esc(dtFull.format(toDate(m.ts)))}</div>` +
        `<div class="r-text">${snippet(plain(m), terms)}</div></a>`;
    }).join('');
    searchView.scrollTop = 0;
  }

  $('#search-form').addEventListener('submit', e => {
    e.preventDefault();
    const q = searchInput.value.trim();
    if (q) location.hash = '#/search/' + encodeURIComponent(q);
    searchInput.blur();
  });

  function showMode(mode) {
    const searching = mode === 'search';
    searchView.hidden = !searching;
    scroller.hidden = searching;
    $('#channel-header').hidden = searching;
    if (searching) { $('#latest-btn').hidden = true; closeThread(true); markActive(null); }
    document.body.classList.remove('nav-open');
  }

  // ------------------------------------------------------------------ lightbox

  const lb = $('#lightbox');
  let lbItems = [], lbIndex = 0;
  function openLightbox(link) {
    const scope = link.closest('.scroller') || document;
    lbItems = [...scope.querySelectorAll('a[data-lightbox]')];
    lbIndex = Math.max(0, lbItems.indexOf(link));
    showLightbox();
    lb.hidden = false;
  }
  function showLightbox() {
    const a = lbItems[lbIndex];
    $('#lb-img').src = a.dataset.lightbox;
    $('#lb-name').textContent = a.dataset.name || '';
    $('#lb-open').href = a.dataset.lightbox;
    $('#lb-prev').hidden = lbIndex === 0;
    $('#lb-next').hidden = lbIndex === lbItems.length - 1;
  }
  const closeLightbox = () => { lb.hidden = true; $('#lb-img').removeAttribute('src'); };
  $('#lb-close').addEventListener('click', closeLightbox);
  $('#lb-prev').addEventListener('click', e => { e.stopPropagation(); if (lbIndex > 0) { lbIndex--; showLightbox(); } });
  $('#lb-next').addEventListener('click', e => { e.stopPropagation(); if (lbIndex < lbItems.length - 1) { lbIndex++; showLightbox(); } });
  lb.addEventListener('click', e => { if (e.target === lb) closeLightbox(); });

  // ------------------------------------------------------------------ global events + routing

  document.addEventListener('click', e => {
    const img = e.target.closest('a[data-lightbox]');
    if (img && !e.ctrlKey && !e.metaKey && !e.shiftKey) { e.preventDefault(); openLightbox(img); return; }
    const th = e.target.closest('[data-thread]');
    if (th && view.id) { e.preventDefault(); location.hash = `#/c/${view.id}/t/${th.dataset.thread}`; }
  });

  document.addEventListener('keydown', e => {
    if (!lb.hidden) {
      if (e.key === 'Escape') closeLightbox();
      if (e.key === 'ArrowLeft') $('#lb-prev').click();
      if (e.key === 'ArrowRight') $('#lb-next').click();
      return;
    }
    const typing = /^(INPUT|TEXTAREA)$/.test(document.activeElement.tagName);
    if ((e.key === '/' && !typing) || (e.key.toLowerCase() === 'k' && (e.ctrlKey || e.metaKey))) {
      e.preventDefault();
      searchInput.focus();
      searchInput.select();
    } else if (e.key === 'Escape') {
      if (typing) document.activeElement.blur();
      else if (!threadEl.hidden) closeThread();
    }
  });

  $('#menu-btn').addEventListener('click', () => document.body.classList.toggle('nav-open'));
  $('#nav-lists').addEventListener('click', e => { if (e.target.closest('.nav-item')) document.body.classList.remove('nav-open'); });

  // Theme: auto -> light -> dark
  const themes = ['auto', 'light', 'dark'];
  function applyTheme(t) {
    if (t === 'auto') document.documentElement.removeAttribute('data-theme');
    else document.documentElement.setAttribute('data-theme', t);
    $('#theme-btn').textContent = 'Theme: ' + t;
  }
  let theme = store.get('sa-theme') || 'auto';
  applyTheme(theme);
  $('#theme-btn').addEventListener('click', () => {
    theme = themes[(themes.indexOf(theme) + 1) % themes.length];
    store.set('sa-theme', theme);
    applyTheme(theme);
  });

  function defaultChannel() {
    const last = store.get('sa-last');
    if (last && CH[last]) return last;
    const general = CHANNELS.find(c => c.name === 'general') ||
      CHANNELS.filter(c => c.type === 'public').sort((a, b) => b.count - a.count)[0] || CHANNELS[0];
    return general.id;
  }

  async function route() {
    const mine = ++turn;
    const parts = location.hash.replace(/^#\/?/, '').split('/');
    try {
      if (parts[0] === 'search' && parts[1]) return await runSearch(decodeURIComponent(parts.slice(1).join('/')));
      if (parts[0] === 'c' && CH[parts[1]]) {
        const [, id, kind, a, b] = parts;
        if (kind === 'm') return await showChannel(id, a);
        if (kind === 't') {
          const sameChannel = view.id === id && searchView.hidden;
          await showChannel(id, sameChannel ? undefined : a);
          if (mine !== turn) return;
          return await openThread(id, a, b);
        }
        return await showChannel(id);
      }
      await showChannel(defaultChannel());
    } catch (err) {
      if (mine !== turn) return;
      list.innerHTML = `<div class="empty-state">${esc(err.message)}<br>Open Slack Archiver, click <b>Update archive</b>, then reload this page.</div>`;
    }
  }

  renderSidebar();
  window.addEventListener('hashchange', route);
  route();
})();
