'use strict';

const API = '/j8buddies/api';
const $ = selector => document.querySelector(selector);
const icon = name => `<svg class="icon" aria-hidden="true"><use href="#i-${name}"/></svg>`;
const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, character => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[character]));
const scoreText = value => Number(value).toFixed(1);
const displayName = resource => resource.title || resource.address;
const selectedFiles = input => [...input.files];
let collection = {resources: [], users: [], revision: -1};
let activeUser = null;
let activeFilter = 'all';
let ratingResource = null;
let previewResource = null;
let pendingAction = null;
let selectedLogin = null;
let deleteResourceId = null;
let deletingResource = false;
let pendingPreviewDelete = null;
let deletingPreview = false;
let toastTimer;

function avatar(user) {
  return `<span class="avatar" data-color="${user.id % 4}" aria-hidden="true">${escapeHTML([...user.nickname][0])}</span>`;
}

function toast(message) {
  clearTimeout(toastTimer);
  $('#toast').textContent = message;
  $('#toast').classList.add('visible');
  toastTimer = setTimeout(() => $('#toast').classList.remove('visible'), 3200);
}

async function request(path, options = {}) {
  const response = await fetch(API + path, {cache: 'no-store', ...options});
  if (!response.ok) {
    let message = '请求未完成，请稍后重试';
    try {
      const error = await response.json();
      if (typeof error.detail === 'string') message = error.detail;
      else if (Array.isArray(error.detail)) message = error.detail[0]?.msg?.replace(/^Value error, /, '') || '请检查填写的内容';
    } catch { /* Keep a readable error when an intermediary returns non-JSON. */ }
    const error = new Error(message);
    error.status = response.status;
    throw error;
  }
  return response.json();
}

const post = (path, data) => request(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)});

async function refresh() {
  const incoming = await request('/state');
  if (incoming.revision < collection.revision) return;
  collection = incoming;
  activeUser = incoming.current_user?.id ?? null;
  render();
}

function render() {
  const totalRatings = collection.resources.reduce((sum, resource) => sum + resource.ratings.length, 0);
  $('#stat-resources').textContent = String(collection.resources.length).padStart(2, '0');
  $('#stat-ratings').textContent = String(totalRatings).padStart(2, '0');
  $('#stat-users').textContent = String(collection.users.length).padStart(2, '0');
  $('#nav-count').textContent = collection.resources.length;
  $('#filter-count').textContent = collection.resources.length;
  renderIdentity();
  renderList();
  if ($('#identity-dialog').open) {
    renderIdentityOptions();
    if (selectedLogin && !collection.users.some(user => user.id === selectedLogin.id)) setAccountMode(null);
  }
  const exists = identity => collection.resources.some(resource => resource.id === identity);
  if ($('#preview-dialog').open && previewResource) {
    if (exists(previewResource)) renderPreview();
    else { $('#preview-dialog').close(); toast('这条资源已从共享资源库移除'); }
  }
  if ($('#rating-dialog').open && ratingResource && !exists(ratingResource)) {
    $('#rating-dialog').close();
    toast('这条资源已从共享资源库移除');
  }
  if ($('#delete-dialog').open && deleteResourceId && !deletingResource && !exists(deleteResourceId)) {
    $('#delete-dialog').close();
    toast('这条资源已被删除');
  }
  if ($('#delete-preview-dialog').open && pendingPreviewDelete && !deletingPreview) {
    const target = pendingPreviewDelete;
    const present = collection.resources.find(resource => resource.id === target.resourceId)?.previews.some(preview => preview.id === target.id && preview.url === target.url);
    if (!present) { $('#delete-preview-dialog').close(); pendingPreviewDelete = null; toast('这份预览已被删除'); }
  }
}

function renderIdentity() {
  const user = collection.users.find(user => user.id === activeUser);
  $('#identity-label').textContent = user ? user.nickname : '选择扎啤';
  const badge = $('#identity-avatar');
  badge.classList.toggle('avatar-neutral', !user);
  badge.dataset.color = user ? user.id % 4 : '';
  badge.innerHTML = user ? escapeHTML([...user.nickname][0]) : icon('user');
}

function resourceType(resource) {
  if (/^magnet:/i.test(resource.address)) return '磁力';
  if (/\.torrent(?:$|[?#])/i.test(resource.address)) return '种子';
  if (/^https?:\/\//i.test(resource.address)) return '网址';
  return resource.address && resource.title ? '资源' : '名称';
}

function safeLink(address) {
  try {
    const url = new URL(address);
    return ['http:', 'https:', 'magnet:'].includes(url.protocol) ? url.href : null;
  } catch { return null; }
}

function renderResource(resource) {
  const title = escapeHTML(displayName(resource));
  const href = safeLink(resource.address);
  const images = resource.previews.filter(preview => preview.kind === 'image');
  const audios = resource.previews.filter(preview => preview.kind === 'audio');
  const videos = resource.previews.filter(preview => preview.kind === 'video');
  const ownRating = resource.ratings.find(rating => rating.user_id === activeUser);
  const date = new Date(resource.created_at).toLocaleDateString('zh-CN', {month: '2-digit', day: '2-digit'}).replace('/', '.');
  let tiles = '';
  const showImages = images.slice(0, audios.length || videos.length ? 1 : 2);
  showImages.forEach((preview, index) => {
    tiles += `<button class="preview-tile" data-action="preview" data-id="${resource.id}" aria-label="查看 ${title} 的图片预览"><img src="${preview.url}" alt="${escapeHTML(preview.original_name)}" loading="lazy">${!audios.length && index === 1 && images.length > 2 ? `<span class="preview-more">+${images.length - 2}</span>` : ''}</button>`;
  });
  if (videos.length) tiles += `<button class="preview-tile video-tile" data-action="preview" data-id="${resource.id}" data-preview="${videos[0].id}" aria-label="播放视频预览"><video src="${videos[0].url}" muted playsinline preload="metadata" tabindex="-1" aria-hidden="true"></video><span class="video-play">${icon('play')}</span><span class="video-tile-label">${videos.length} 段视频</span></button>`;
  if (audios.length) tiles += `<button class="preview-tile audio-tile" data-action="preview" data-id="${resource.id}" aria-label="收听音频预览">${icon('audio')}<span>${audios.length} 段音频</span></button>`;
  return `<article class="resource-row" data-resource-id="${resource.id}">
    <div class="resource-main"><div class="resource-meta"><span class="resource-index">#${String(resource.id).padStart(3, '0')}</span><span class="type-pill">${resourceType(resource)}</span>${resource.is_demo ? '<span class="demo-pill" title="预置体验数据，并非真实资源推荐">示例</span>' : ''}<span class="resource-operations"><button class="resource-delete" data-action="delete" data-id="${resource.id}" aria-label="删除 ${title}">${icon('trash')}删除</button></span></div><h3>${title}</h3>${resource.note ? `<p class="resource-description">${escapeHTML(resource.note)}</p>` : ''}<div class="address-line">${icon('link')}${href ? `<a class="resource-address" href="${escapeHTML(href)}" target="_blank" rel="noopener noreferrer" title="${escapeHTML(resource.address)}">${escapeHTML(resource.address)}</a>` : `<span class="resource-address" title="${escapeHTML(resource.address || displayName(resource))}">${escapeHTML(resource.address || '以名称收录')}</span>`}<button class="icon-button" data-action="copy" data-id="${resource.id}" aria-label="复制资源地址" title="复制资源地址">${icon('copy')}</button></div></div>
    <div class="resource-rating"><div class="rating-top"><strong class="rating-number ${resource.average === null ? 'unrated' : ''}">${resource.average === null ? '—' : scoreText(resource.average)}</strong><span class="rating-denominator">/ 10<span class="rating-people">${resource.ratings.length} 人评分</span></span><button class="rating-action" data-action="rate" data-id="${resource.id}">${icon('star')}${ownRating ? '修改评分' : '我要评分'}</button></div><div class="rating-list">${resource.ratings.length ? resource.ratings.map(rating => `<div class="rating-detail"><div class="rating-entry ${rating.user_id === activeUser ? 'mine' : ''}">${avatar({id: rating.user_id, nickname: rating.nickname})}<span class="rater-name">${escapeHTML(rating.nickname)}${rating.user_id === activeUser ? '<span class="you-badge">我</span>' : ''}</span><span class="rater-score">${scoreText(rating.score)}</span></div>${rating.comment ? `<p class="rating-comment">${escapeHTML(rating.comment)}</p>` : ''}</div>`).join('') : '<p class="no-ratings">还没有评价<br>你的第一份看法，也很重要。</p>'}</div></div>
    <div class="resource-preview"><div class="preview-heading"><span>${resource.previews.length ? [images.length ? `${images.length} 张图片` : '', videos.length ? `${videos.length} 段视频` : '', audios.length ? `${audios.length} 段音频` : ''].filter(Boolean).join(' · ') : '图片 / 音频 / 视频'}</span><button class="text-button" data-action="upload" data-id="${resource.id}">${icon('plus')}添加</button></div>${tiles ? `<div class="preview-tiles ${images.length && videos.length && audios.length ? 'with-audio-video' : ''}">${tiles}</div>` : `<button class="preview-empty" data-action="upload" data-id="${resource.id}">${icon('image')}<span>给它添一份预览</span></button>`}<div class="preview-bottom"><span>${date} 收录</span>${tiles ? `<button class="text-button" data-action="preview" data-id="${resource.id}">查看预览 ${icon('arrow')}</button>` : '<span>等待你的分享</span>'}</div></div>
  </article>`;
}

function renderList() {
  const query = $('#search-input').value.trim().toLocaleLowerCase();
  let resources = collection.resources.filter(resource => {
    const rated = resource.ratings.some(rating => rating.user_id === activeUser);
    if (activeFilter === 'rated' && (!activeUser || !rated)) return false;
    if (activeFilter === 'unrated' && (!activeUser || rated)) return false;
    return !query || [resource.title, resource.address, resource.note, ...resource.ratings.map(rating => rating.nickname)].join(' ').toLocaleLowerCase().includes(query);
  });
  const sorting = $('#sort-select').value;
  resources.sort((a, b) => {
    if (sorting === 'score' || sorting === 'score-asc') {
      if (a.average === null && b.average !== null) return 1;
      if (b.average === null && a.average !== null) return -1;
      return (sorting === 'score' ? (b.average ?? 0) - (a.average ?? 0) : (a.average ?? 0) - (b.average ?? 0)) || b.ratings.length - a.ratings.length || b.id - a.id;
    }
    return sorting === 'oldest' ? a.id - b.id : b.id - a.id;
  });
  $('#score-sort-button').setAttribute('aria-pressed', String(sorting.startsWith('score')));
  $('#score-sort-label').textContent = sorting === 'score' ? '高分优先 ↓' : sorting === 'score-asc' ? '低分优先 ↑' : '按评分排序';
  if (resources.length) $('#resource-list').innerHTML = resources.map(renderResource).join('');
  else {
    const needsIdentity = activeFilter !== 'all' && !activeUser;
    const needsLogin = !activeUser;
    $('#resource-list').innerHTML = `<div class="empty-state">${icon(needsLogin || needsIdentity ? 'user' : query ? 'search' : 'box')}<h3>${needsLogin ? '登录后查看共享资源' : needsIdentity ? '先选择你的身份' : query ? '暂时没有找到相关资源' : activeFilter === 'rated' ? '还没有留下评分' : activeFilter === 'unrated' ? '这些资源，你都评过了' : '第一份好资源，等你来分享'}</h3><p>${needsLogin ? '选择昵称并输入密码，才能查看资源、评价和预览。' : needsIdentity ? '选择昵称，就能查看自己的评分记录。' : query ? '试试其他关键词，或者分享一份新的发现。' : activeFilter === 'all' ? '从一个名称、一条链接开始，一起填满这里。' : '慢慢发现，按自己的感受打分。'}</p>${needsLogin || needsIdentity ? '<button class="button secondary" data-action="identity">登录</button>' : !query && activeFilter === 'all' ? '<button class="button primary" data-action="new-resource">添加资源</button>' : ''}</div>`;
  }
  $('#list-caption').textContent = `显示 ${resources.length} / ${collection.resources.length} 份资源`;
}

function openDialog(id) {
  const dialog = $(id);
  dialog.querySelectorAll('.form-error').forEach(element => element.textContent = '');
  if (!dialog.open) dialog.showModal();
  return dialog;
}

function renderIdentityOptions() {
  $('#identity-list').innerHTML = collection.users.length ? collection.users.map(user => `<button class="identity-option ${user.id === activeUser ? 'selected' : ''}" data-user="${user.id}">${avatar(user)}<span>${escapeHTML(user.nickname)}<small>${user.id === activeUser ? '当前扎啤' : user.needs_password ? '首次设置密码' : '密码登录'}</small></span>${icon(user.id === activeUser ? 'check' : 'arrow')}</button>`).join('') : '<p class="modal-description">还没有扎啤，来创建第一个吧。</p>';
  $('#logout-button').hidden = !activeUser;
}

function showIdentity() {
  selectedLogin = null;
  $('#login-form').reset();
  $('#identity-form').reset();
  setAccountMode(null);
  renderIdentityOptions();
  openDialog('#identity-dialog');
}

function setAccountMode(user) {
  selectedLogin = user;
  $('#login-form').hidden = !user;
  $('#identity-form').hidden = Boolean(user);
  $('#registration-divider').hidden = Boolean(user);
  if (!user) return;
  $('#login-target-name').textContent = user.nickname;
  $('#login-target-avatar').innerHTML = avatar(user);
  $('#login-mode-label').textContent = user.needs_password ? '首次使用，先为这个扎啤设置密码' : '输入密码，登录这个扎啤';
  $('#login-password-label').textContent = user.needs_password ? '设置密码' : '登录密码';
  $('#login-password').minLength = user.needs_password ? 8 : 1;
  $('#login-password').autocomplete = user.needs_password ? 'new-password' : 'current-password';
  $('#login-password').value = '';
  $('#login-confirm').value = '';
  $('#login-confirm').required = Boolean(user.needs_password);
  $('#login-confirm-group').hidden = !user.needs_password;
  $('#legacy-password-hint').hidden = !user.needs_password;
  $('#login-submit').innerHTML = (user.needs_password ? '设置并登录' : '登录扎啤') + icon('arrow');
  $('#login-form .form-error').textContent = '';
  $('#login-password').focus();
}

async function finishSignIn() {
  await refresh();
  const resume = pendingAction;
  pendingAction = null;
  $('#identity-dialog').close();
  localStorage.setItem('j8buddies.sessionEvent', String(Date.now()));
  toast(`已登录 ${collection.current_user.nickname}`);
  if (resume) resume();
}

function updateScore(value) {
  $('#score-range').value = value;
  $('#score-output').value = scoreText(value);
  $('#score-range').style.background = `linear-gradient(to right, #9b6d76 ${Number(value) * 10}%, #e6dfd9 ${Number(value) * 10}%)`;
}

function showRating(identity) {
  if (!activeUser) { pendingAction = () => showRating(identity); showIdentity(); return; }
  const resource = collection.resources.find(resource => resource.id === identity);
  if (!resource) return;
  ratingResource = identity;
  $('#rating-resource-title').textContent = displayName(resource);
  $('#rating-user').value = collection.current_user.nickname;
  const own = resource.ratings.find(rating => rating.user_id === activeUser);
  updateScore(own?.score ?? 8);
  $('#rating-comment').value = own?.comment || '';
  openDialog('#rating-dialog');
}

function renderPreview(force = false) {
  const resource = collection.resources.find(resource => resource.id === previewResource);
  if (!resource) return;
  $('#preview-title').textContent = displayName(resource);
  $('#preview-count').textContent = `${resource.previews.length} 份预览 · 图片可点击放大`;
  const signature = resource.previews.map(preview => preview.url).join(',');
  if (!force && $('#preview-content').dataset.signature === signature) return;
  $('#preview-content').dataset.signature = signature;
  $('#preview-content').querySelectorAll('audio, video').forEach(media => media.pause());
  $('#preview-content').innerHTML = resource.previews.length ? resource.previews.map(preview => {
    const caption = `<figcaption class="preview-caption"><span class="preview-filename" title="${escapeHTML(preview.original_name)}">${escapeHTML(preview.original_name)}</span><button class="preview-delete" data-action="delete-preview" data-id="${resource.id}" data-preview="${preview.id}" aria-label="删除预览 ${escapeHTML(preview.original_name)}">${icon('trash')}删除</button></figcaption>`;
    if (preview.kind === 'image') return `<figure class="preview-card" data-preview-id="${preview.id}"><img src="${preview.url}" alt="${escapeHTML(preview.original_name)}" tabindex="0" role="button" aria-label="放大或缩小图片">${caption}</figure>`;
    if (preview.kind === 'video') return `<figure class="preview-card video-card" data-preview-id="${preview.id}"><video controls playsinline preload="metadata" src="${preview.url}" aria-label="${escapeHTML(preview.original_name)}"></video>${caption}</figure>`;
    return `<figure class="preview-card audio-card" data-preview-id="${preview.id}">${icon('audio')}<audio controls preload="metadata" src="${preview.url}" aria-label="${escapeHTML(preview.original_name)}"></audio>${caption}</figure>`;
  }).join('') : `<div class="empty-state">${icon('image')}<h3>还没有预览</h3><p>添加图片、音频或视频，让扎啤先睹为快。</p></div>`;
}

function showPreview(identity, focusedPreview = null) {
  previewResource = identity;
  renderPreview(true);
  openDialog('#preview-dialog');
  if (focusedPreview) {
    const card = document.querySelector(`[data-preview-id="${focusedPreview}"]`);
    card?.scrollIntoView({block: 'nearest'});
    card?.querySelector('video')?.play().catch(() => {});
  }
}

function showResourceForm() {
  if (!activeUser) { pendingAction = showResourceForm; showIdentity(); return; }
  $('#resource-form').reset();
  delete $('#resource-form').dataset.createdId;
  $('#resource-file-label').textContent = '选择图片、音频或视频';
  openDialog('#resource-dialog');
}

function showDelete(identity) {
  if (!activeUser) { pendingAction = () => showDelete(identity); showIdentity(); return; }
  const resource = collection.resources.find(resource => resource.id === identity);
  if (!resource) return;
  deleteResourceId = identity;
  $('#delete-resource-title').textContent = displayName(resource);
  $('#delete-description').textContent = `这份资源及其 ${resource.ratings.length} 份评分、${resource.previews.length} 份预览将从共享资源库中删除。`;
  openDialog('#delete-dialog');
}

function showDeletePreview(resourceId, identity, expectedUrl = null) {
  const resource = collection.resources.find(resource => resource.id === resourceId);
  const preview = resource?.previews.find(preview => preview.id === identity);
  if (!preview || (expectedUrl && preview.url !== expectedUrl)) { toast('这份预览已经不存在'); return; }
  if (!activeUser) {
    $('#preview-dialog').close();
    pendingAction = () => { showPreview(resourceId); showDeletePreview(resourceId, identity, preview.url); };
    showIdentity();
    return;
  }
  pendingPreviewDelete = {resourceId, id: identity, url: preview.url};
  const kind = {image: '图片', audio: '音频', video: '视频'}[preview.kind] || '预览';
  $('#delete-preview-name').textContent = preview.original_name;
  $('#delete-preview-description').textContent = `将从这条资源移除选中的${kind}。资源、评分和其他预览都会保留，其他扎啤的页面会同步更新。`;
  openDialog('#delete-preview-dialog');
}

async function uploadFiles(identity, files) {
  const body = new FormData();
  files.forEach(file => body.append('files', file));
  return request(`/resources/${identity}/previews`, {method: 'POST', body});
}

async function copyAddress(resource) {
  const text = resource.address || resource.title;
  try {
    if (window.isSecureContext && navigator.clipboard) await navigator.clipboard.writeText(text);
    else {
      const input = document.createElement('textarea');
      input.value = text;
      input.style.cssText = 'position:fixed;left:-9999px;top:0';
      document.body.append(input);
      input.select();
      const copied = document.execCommand('copy');
      input.remove();
      if (!copied) throw new Error('copy failed');
    }
    toast('资源信息已复制');
  } catch { toast('复制未完成，请选中地址手动复制'); }
}

function setConnection(connected) {
  $('#connection').classList.toggle('offline', !connected);
  $('#connection-label').textContent = connected ? '实时同步中' : '正在重连';
}

document.addEventListener('click', event => {
  const close = event.target.closest('[data-close]');
  if (close) close.closest('dialog').close();
  const action = event.target.closest('[data-action]');
  if (!action) return;
  const identity = Number(action.dataset.id);
  switch (action.dataset.action) {
    case 'rate': showRating(identity); break;
    case 'preview': showPreview(identity, Number(action.dataset.preview) || null); break;
    case 'upload':
      if (!activeUser) { pendingAction = () => showPreview(identity); showIdentity(); }
      else { showPreview(identity); $('#preview-files').click(); }
      break;
    case 'copy': copyAddress(collection.resources.find(resource => resource.id === identity)); break;
    case 'delete': showDelete(identity); break;
    case 'delete-preview': showDeletePreview(identity, Number(action.dataset.preview)); break;
    case 'identity': showIdentity(); break;
    case 'new-resource': showResourceForm(); break;
    case 'retry': initialize(); break;
  }
});

document.querySelectorAll('dialog').forEach(dialog => {
  dialog.addEventListener('click', event => {
    if (event.target !== dialog) return;
    const bounds = dialog.getBoundingClientRect();
    if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) dialog.close();
  });
});

$('#identity-button').addEventListener('click', showIdentity);
$('#help-button').addEventListener('click', () => openDialog('#help-dialog'));
$('#add-resource-button').addEventListener('click', showResourceForm);
$('#identity-list').addEventListener('click', event => {
  const option = event.target.closest('[data-user]');
  if (option) setAccountMode(collection.users.find(user => user.id === Number(option.dataset.user)));
});
$('#identity-dialog').addEventListener('close', () => {
  pendingAction = null;
  $('#login-form').reset();
  $('#identity-form').reset();
});
$('#back-to-register').addEventListener('click', () => setAccountMode(null));
$('#identity-form').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector('button[type=submit]');
  const error = form.querySelector('.form-error');
  error.textContent = '';
  if ($('#register-password').value !== $('#register-confirm').value) {
    error.textContent = '两次密码不一致，请重新确认。';
    return;
  }
  button.disabled = true;
  try {
    await post('/users', {nickname: $('#nickname-input').value.trim(), password: $('#register-password').value});
    await finishSignIn();
  } catch (exception) { error.textContent = exception.message; }
  finally { button.disabled = false; }
});

$('#login-form').addEventListener('submit', async event => {
  event.preventDefault();
  if (!selectedLogin) return;
  const button = $('#login-submit');
  const error = $('#login-form .form-error');
  error.textContent = '';
  if (selectedLogin.needs_password && $('#login-password').value !== $('#login-confirm').value) {
    error.textContent = '两次密码不一致，请重新确认。';
    return;
  }
  button.disabled = true;
  try {
    const payload = {password: $('#login-password').value};
    if (selectedLogin.needs_password) await post(`/users/${selectedLogin.id}/password`, payload);
    else await post('/session', {...payload, user_id: selectedLogin.id});
    await finishSignIn();
  } catch (exception) { error.textContent = exception.message; }
  finally { button.disabled = false; }
});
$('#logout-button').addEventListener('click', async () => {
  try {
    await request('/session', {method: 'DELETE'});
    pendingAction = null;
    $('#identity-dialog').close();
    await refresh();
    localStorage.setItem('j8buddies.sessionEvent', String(Date.now()));
    toast('已退出当前扎啤');
  } catch (exception) { toast(exception.message); }
});

$('#resource-form').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector('button[type=submit]');
  const error = form.querySelector('.form-error');
  error.textContent = '';
  const title = $('#resource-title').value.trim(), address = $('#resource-address').value.trim();
  if (!title && !address) { error.textContent = '资源名称和资源地址，请至少填写一项。'; return; }
  button.disabled = true;
  const oldText = button.innerHTML;
  button.textContent = '正在发布…';
  try {
    let identity = Number(form.dataset.createdId);
    if (!identity) {
      const resource = await post('/resources', {title, address, note: $('#resource-note').value.trim()});
      identity = resource.id;
      form.dataset.createdId = String(identity);
    }
    const files = selectedFiles($('#resource-files'));
    if (files.length) await uploadFiles(identity, files);
    await refresh();
    $('#resource-dialog').close();
    $('#search-input').value = '';
    setFilter('all');
    toast('新发现已分享给大家');
  } catch (exception) {
    error.textContent = (form.dataset.createdId ? '资源已保存，预览未完成。可重试，或关闭后到该资源添加预览。' : '') + exception.message;
    refresh().catch(() => {});
  } finally { button.disabled = false; button.innerHTML = oldText; }
});

$('#resource-files').addEventListener('change', event => {
  const files = selectedFiles(event.target);
  $('#resource-file-label').textContent = files.length ? `已选择 ${files.length} 个文件` : '选择图片、音频或视频';
});
$('#score-range').addEventListener('input', event => updateScore(event.target.value));
$('#switch-rating-user').addEventListener('click', () => {
  const identity = ratingResource;
  $('#rating-dialog').close();
  pendingAction = () => showRating(identity);
  showIdentity();
});
$('#rating-form').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector('button[type=submit]');
  const error = form.querySelector('.form-error');
  button.disabled = true;
  error.textContent = '';
  try {
    await post(`/resources/${ratingResource}/ratings`, {user_id: activeUser, score: Number($('#score-range').value), comment: $('#rating-comment').value.trim()});
    await refresh();
    $('#rating-dialog').close();
    toast('评分已保存，扎啤的页面也已同步');
  } catch (exception) { error.textContent = exception.message; }
  finally { button.disabled = false; }
});

$('#delete-form').addEventListener('submit', async event => {
  event.preventDefault();
  if (deletingResource || deleteResourceId === null) return;
  const form = event.currentTarget;
  const button = form.querySelector('button[type=submit]');
  const error = form.querySelector('.form-error');
  error.textContent = '';
  deletingResource = true;
  button.disabled = true;
  try {
    await request(`/resources/${deleteResourceId}`, {method: 'DELETE'});
    $('#delete-dialog').close();
    deleteResourceId = null;
    await refresh();
    toast('资源已删除，其他扎啤的页面会同步更新');
  } catch (exception) {
    if (exception.status === 404) {
      $('#delete-dialog').close();
      deleteResourceId = null;
      await refresh().catch(() => {});
      toast('这条资源已经被删除');
    } else error.textContent = exception.message;
  } finally {
    deletingResource = false;
    button.disabled = false;
  }
});

$('#delete-preview-form').addEventListener('submit', async event => {
  event.preventDefault();
  if (deletingPreview || !pendingPreviewDelete) return;
  const target = {...pendingPreviewDelete};
  const button = event.currentTarget.querySelector('button[type=submit]');
  const error = event.currentTarget.querySelector('.form-error');
  deletingPreview = true;
  button.disabled = true;
  error.textContent = '';
  const card = document.querySelector(`#preview-content [data-preview-id="${target.id}"]`);
  card?.querySelectorAll('audio, video').forEach(media => {
    media.pause();
    media.removeAttribute('src');
    media.load();
  });
  try {
    const version = new URL(target.url, location.origin).searchParams.get('v');
    await request(`/resources/${target.resourceId}/previews/${target.id}?v=${encodeURIComponent(version)}`, {method: 'DELETE'});
    $('#delete-preview-dialog').close();
    pendingPreviewDelete = null;
    await refresh();
    toast('预览已删除，资源和评分保留');
  } catch (exception) {
    if (exception.status === 404) {
      $('#delete-preview-dialog').close();
      pendingPreviewDelete = null;
      await refresh().catch(() => {});
      toast('这份预览已经被删除');
    } else { error.textContent = exception.message; renderPreview(true); }
  } finally {
    deletingPreview = false;
    button.disabled = false;
  }
});

$('#upload-preview-button').addEventListener('click', () => {
  if (!activeUser) {
    const identity = previewResource;
    $('#preview-dialog').close();
    pendingAction = () => showPreview(identity);
    showIdentity();
  } else $('#preview-files').click();
});
$('#preview-files').addEventListener('change', async event => {
  const files = selectedFiles(event.target);
  if (!files.length) return;
  const identity = previewResource;
  const button = $('#upload-preview-button');
  const error = $('#preview-dialog .form-error');
  const oldText = button.innerHTML;
  button.disabled = true;
  button.textContent = '正在上传…';
  error.textContent = '';
  try {
    await uploadFiles(identity, files);
    await refresh();
    toast(`${files.length} 份预览已添加`);
  } catch (exception) { error.textContent = exception.message; }
  finally { button.disabled = false; button.innerHTML = oldText; event.target.value = ''; }
});
$('#preview-content').addEventListener('click', event => {
  if (event.target.tagName === 'IMG') event.target.closest('figure').classList.toggle('expanded');
});
$('#preview-content').addEventListener('keydown', event => {
  if (event.target.tagName === 'IMG' && ['Enter', ' '].includes(event.key)) {
    event.preventDefault();
    event.target.closest('figure').classList.toggle('expanded');
  }
});
$('#preview-dialog').addEventListener('close', () => $('#preview-content').querySelectorAll('audio, video').forEach(media => media.pause()));

function setFilter(filter) {
  activeFilter = filter;
  document.querySelectorAll('[data-filter]').forEach(button => {
    button.classList.toggle('active', button.dataset.filter === filter);
    button.setAttribute('aria-pressed', String(button.dataset.filter === filter));
  });
  renderList();
}
document.querySelectorAll('[data-filter]').forEach(button => button.addEventListener('click', () => setFilter(button.dataset.filter)));
$('#search-input').addEventListener('input', renderList);
$('#sort-select').addEventListener('change', renderList);
$('#score-sort-button').addEventListener('click', () => {
  $('#sort-select').value = $('#sort-select').value === 'score' ? 'score-asc' : 'score';
  renderList();
});
window.addEventListener('storage', event => {
  if (event.key === 'j8buddies.sessionEvent') refresh().catch(() => {});
});

let liveConnection;
async function initialize() {
  try {
    await refresh();
    liveConnection?.close();
    liveConnection = new EventSource(API + '/events');
    liveConnection.addEventListener('open', () => setConnection(true));
    liveConnection.addEventListener('update', event => {
      const {revision} = JSON.parse(event.data);
      if (revision > collection.revision) refresh().catch(() => setConnection(false));
    });
    liveConnection.addEventListener('error', () => setConnection(false));
  } catch {
    setConnection(false);
    $('#resource-list').innerHTML = `<div class="empty-state">${icon('info')}<h3>暂时没有连接上资源库</h3><p>请确认网站服务仍在运行，再试一次。</p><button class="button secondary" data-action="retry">重新连接</button></div>`;
    $('#list-caption').textContent = '等待连接';
  }
}

const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
let motionPaused = reducedMotion.matches || localStorage.getItem('j8buddies.motionPaused') === 'true';
function updateMotion() {
  document.body.classList.toggle('motion-paused', motionPaused);
  $('#motion-toggle').setAttribute('aria-pressed', String(motionPaused));
  $('#motion-toggle').innerHTML = icon(motionPaused ? 'play' : 'pause') + `<span>${motionPaused ? '开启流动' : '暂停流动'}</span>`;
  $('#motion-toggle').hidden = reducedMotion.matches;
}
$('#motion-toggle').addEventListener('click', () => {
  motionPaused = !motionPaused;
  localStorage.setItem('j8buddies.motionPaused', String(motionPaused));
  updateMotion();
});
reducedMotion.addEventListener('change', () => { motionPaused = reducedMotion.matches; updateMotion(); });
updateMotion();
initialize();
