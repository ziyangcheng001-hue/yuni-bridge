(() => {
  'use strict';

  const IS_REMOTE_ORIGIN = /\.trycloudflare\.com$/i.test(location.hostname);
  const STORAGE_KEY = IS_REMOTE_ORIGIN ? 'yuni-bridge-remote-device-v3' : 'yuni-bridge-device-v2';
  const VIEWED_KEY = 'yuni-bridge-viewed-v2';
  const POLL_MS = 3500;
  const LEGACY_INFERRED_NAMES = new Set(['这台电脑', 'Android 手机', 'iPhone / iPad']);

  const state = {
    identity: null,
    status: null,
    devices: [],
    devicesSignature: '',
    inbox: [],
    inboxSignature: '',
    files: [],
    targetId: null,
    uploading: false,
    activeRequest: null,
    installPrompt: null,
    pollTimer: null,
  };

  const el = {};

  class PairingRequiredError extends Error {
    constructor(message, status) {
      super(message);
      this.name = 'PairingRequiredError';
      this.status = status;
    }
  }

  const icons = {
    computer: '<svg aria-hidden="true" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="13" rx="2"/><path d="M8 21h8m-4-4v4"/></svg>',
    phone: '<svg aria-hidden="true" viewBox="0 0 24 24"><rect x="7" y="2" width="10" height="20" rx="2"/><path d="M11 18h2"/></svg>',
    file: '<svg aria-hidden="true" viewBox="0 0 24 24"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/></svg>',
    trash: '<svg aria-hidden="true" viewBox="0 0 24 24"><path d="M3 6h18M8 6V4h8v2m3 0-1 15H6L5 6m5 4v7m4-7v7"/></svg>',
    close: '<svg aria-hidden="true" viewBox="0 0 24 24"><path d="m6 6 12 12M18 6 6 18"/></svg>',
  };

  function cacheElements() {
    const ids = [
      'identityButton', 'statusDot', 'deviceName', 'offlineBanner', 'retryButton', 'hostAccessPanel',
      'deviceSummary', 'deviceList', 'deviceEmpty', 'connectCard', 'connectUrl',
      'copyUrlButton', 'refreshButton', 'dropzone', 'chooseFilesButton',
      'chooseFolderButton', 'fileInput', 'folderInput', 'fileQueue', 'clearButton',
      'transferProgress', 'progressLabel', 'progressValue', 'progressBar', 'cancelTransferButton',
      'selectionSummary', 'sendButton', 'inboxBadge', 'inboxList', 'inboxEmpty',
      'refreshInboxButton', 'installButton', 'nameModal', 'closeNameModal',
      'cancelNameButton', 'saveNameButton', 'unpairButton', 'nameInput', 'toastRegion',
      'remoteCard', 'remoteUrl', 'copyRemoteUrlButton', 'pairingCode',
      'pairingExpiry', 'rotatePairingButton', 'pairingModal', 'pairingInput',
      'pairingError', 'pairingSubmitButton',
    ];
    ids.forEach((id) => { el[id] = document.getElementById(id); });
    el.viewButtons = [...document.querySelectorAll('[data-view]')];
    el.viewPanels = [...document.querySelectorAll('[data-view-panel]')];
    el.viewSwitcher = document.querySelector('.view-switcher');
  }

  function inferredDevice() {
    if (IS_REMOTE_ORIGIN) return { kind: 'browser', name: '远程设备' };
    const ua = navigator.userAgent;
    if (/iPhone|iPad|Android/i.test(ua)) {
      const platform = /iPhone|iPad/i.test(ua) ? 'iPhone / iPad' : 'Android 手机';
      return { kind: 'phone', name: platform };
    }
    return { kind: 'computer', name: '这台电脑' };
  }

  function storedIdentity() {
    try { return JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null'); }
    catch (_error) { return null; }
  }

  async function register(pairingCode = '') {
    const stored = storedIdentity() || {};
    const inferred = inferredDevice();
    const storedName = IS_REMOTE_ORIGIN && LEGACY_INFERRED_NAMES.has(stored.name) ? '' : stored.name;
    const payload = {
      id: stored.id,
      secret: stored.secret,
      name: storedName || inferred.name,
      kind: IS_REMOTE_ORIGIN ? inferred.kind : (stored.kind || inferred.kind),
    };
    if (pairingCode) payload.pairing_code = pairingCode;
    const response = await fetch('/api/device/register', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!response.ok) {
      const detail = await response.json().catch(() => ({}));
      if (detail.code_required) throw new PairingRequiredError(detail.error || '需要配对码', response.status);
      throw new Error(detail.error || '无法注册设备');
    }
    state.identity = await response.json();
    localStorage.setItem(STORAGE_KEY, JSON.stringify(state.identity));
    document.body.classList.toggle('is-host', state.identity.role === 'host');
    document.body.classList.toggle('is-client', state.identity.role !== 'host');
    el.deviceName.textContent = state.identity.name;
    setOnline(true);
  }

  async function api(path, options = {}, retry = true) {
    if (!state.identity) throw new Error('设备尚未就绪');
    const headers = new Headers(options.headers || {});
    headers.set('X-Device-ID', state.identity.id);
    headers.set('X-Device-Secret', state.identity.secret);
    const response = await fetch(path, { ...options, headers });
    if (response.status === 401 && retry) {
      try {
        await register();
      } catch (error) {
        if (error instanceof PairingRequiredError) openPairingModal();
        throw error;
      }
      return api(path, options, false);
    }
    if (!response.ok) {
      const detail = await response.json().catch(() => ({}));
      throw new Error(detail.error || `请求失败 (${response.status})`);
    }
    setOnline(true);
    return response;
  }

  function setOnline(online) {
    el.statusDot.classList.toggle('is-online', online);
    el.offlineBanner.hidden = online;
  }

  async function loadStatus() {
    const response = await fetch('/api/status');
    if (!response.ok) throw new Error('无法读取服务状态');
    state.status = await response.json();
    renderConnectUrl();
  }

  function renderConnectUrl() {
    if (!state.status || !state.identity) return;
    const isHost = state.identity.role === 'host';
    el.hostAccessPanel.hidden = !isHost;
    el.connectCard.hidden = !isHost;
    if (!isHost) {
      el.remoteCard.hidden = true;
      return;
    }
    const url = state.status.urls[0] || `http://${location.hostname}:${state.status.port}`;
    el.connectUrl.textContent = url;
    el.connectUrl.dataset.url = url;
  }

  async function loadPairingInfo() {
    if (!state.identity || state.identity.role !== 'host') {
      el.remoteCard.hidden = true;
      return;
    }
    try {
      const response = await api('/api/pairing');
      const pairing = await response.json();
      el.remoteCard.hidden = !pairing.remote_url;
      if (!pairing.remote_url) return;
      el.remoteUrl.textContent = pairing.remote_url.replace('https://', '');
      el.remoteUrl.dataset.url = pairing.remote_url;
      el.pairingCode.textContent = `${pairing.code.slice(0, 3)} ${pairing.code.slice(3)}`;
      el.pairingCode.dataset.code = pairing.code;
      const minutes = Math.max(1, Math.ceil(pairing.expires_in / 60));
      el.pairingExpiry.textContent = `${minutes} 分钟有效`;
    } catch (_error) {
      el.remoteCard.hidden = true;
    }
  }

  async function refreshDevices(showMotion = false) {
    if (!state.identity || state.uploading) return;
    if (showMotion) el.refreshButton.classList.add('is-spinning');
    try {
      const response = await api('/api/devices');
      const devices = await response.json();
      const signature = JSON.stringify(devices);
      const listChanged = signature !== state.devicesSignature;
      state.devices = devices;
      state.devicesSignature = signature;
      let selectionChanged = false;
      if (state.targetId && !state.devices.some((device) => device.id === state.targetId)) {
        state.targetId = null;
        selectionChanged = true;
      }
      if (!state.targetId && state.devices.length === 1) {
        state.targetId = state.devices[0].id;
        selectionChanged = true;
      }
      if (listChanged) renderDevices();
      else if (selectionChanged) updateDeviceSelection();
    } catch (error) {
      setOnline(false);
      if (showMotion) toast(error.message, 'error');
    } finally {
      setTimeout(() => el.refreshButton.classList.remove('is-spinning'), 700);
    }
  }

  function renderDevices() {
    el.deviceList.replaceChildren();
    state.devices.forEach((device, index) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = `device-card is-entering${device.id === state.targetId ? ' is-selected' : ''}`;
      button.dataset.deviceId = device.id;
      button.setAttribute('role', 'option');
      button.setAttribute('aria-selected', device.id === state.targetId ? 'true' : 'false');
      button.style.animationDelay = `${Math.min(index * 70, 350)}ms`;

      const symbol = document.createElement('span');
      const isPhone = device.kind === 'phone';
      symbol.className = `device-card__icon${isPhone ? ' is-phone' : ''}`;
      symbol.innerHTML = isPhone ? icons.phone : icons.computer;

      const copy = document.createElement('span');
      copy.className = 'device-card__copy';
      const name = document.createElement('strong');
      name.textContent = device.name;
      const detail = document.createElement('span');
      detail.textContent = device.role === 'host' ? '主机收件箱' : (device.ip || '同一网络');
      copy.append(name, detail);

      const status = document.createElement('span');
      status.className = 'device-card__state';
      status.textContent = device.id === state.targetId ? '已选择' : '在线';
      button.append(symbol, copy, status);
      button.addEventListener('click', () => {
        state.targetId = device.id;
        updateDeviceSelection();
        updateSendButton();
      });
      el.deviceList.appendChild(button);
    });
    el.deviceEmpty.hidden = state.devices.length > 0;
    el.deviceSummary.textContent = state.devices.length
      ? `发现 ${state.devices.length} 台可接收设备，选择后即可发送`
      : '等待其他设备加入同一网络';
    updateSendButton();
  }

  function updateDeviceSelection() {
    el.deviceList.querySelectorAll('.device-card').forEach((card) => {
      const selected = card.dataset.deviceId === state.targetId;
      card.classList.toggle('is-selected', selected);
      card.setAttribute('aria-selected', selected ? 'true' : 'false');
      const status = card.querySelector('.device-card__state');
      if (status) status.textContent = selected ? '已选择' : '在线';
    });
  }

  function addFiles(fileList) {
    if (state.uploading) return;
    [...fileList].forEach((file) => {
      const path = file.webkitRelativePath || file.name;
      const key = `${path}\u0000${file.size}\u0000${file.lastModified}`;
      if (!state.files.some((item) => item.key === key)) state.files.push({ file, path, key });
    });
    renderQueue();
  }

  function renderQueue() {
    el.fileQueue.replaceChildren();
    state.files.forEach((item, index) => {
      const row = document.createElement('div');
      row.className = 'queue-item';
      row.style.animationDelay = `${Math.min(index * 35, 280)}ms`;

      const symbol = document.createElement('span');
      symbol.className = 'queue-item__icon';
      symbol.innerHTML = icons.file;
      const copy = document.createElement('span');
      copy.className = 'queue-item__copy';
      const name = document.createElement('strong');
      name.textContent = item.path;
      const size = document.createElement('span');
      size.textContent = formatBytes(item.file.size);
      copy.append(name, size);
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'queue-item__remove';
      remove.dataset.fileName = item.file.name;
      remove.setAttribute('aria-label', `移除 ${item.file.name}`);
      remove.title = `移除 ${item.file.name}`;
      remove.innerHTML = icons.close;
      remove.addEventListener('click', () => {
        if (state.uploading) {
          cancelTransfer();
          return;
        }
        state.files.splice(index, 1);
        renderQueue();
      });
      row.append(symbol, copy, remove);
      el.fileQueue.appendChild(row);
    });
    const total = state.files.reduce((sum, item) => sum + item.file.size, 0);
    el.selectionSummary.textContent = state.files.length
      ? `${state.files.length} 个文件，共 ${formatBytes(total)}`
      : '尚未选择文件';
    el.clearButton.hidden = state.files.length === 0;
    updateSendButton();
  }

  function updateSendButton() {
    el.sendButton.disabled = state.uploading || state.files.length === 0 || !state.targetId;
    const target = state.devices.find((device) => device.id === state.targetId);
    el.sendButton.querySelector('span').textContent = target ? `发送至 ${target.name}` : '发送';
    el.cancelTransferButton.hidden = !state.uploading;
    el.clearButton.disabled = state.uploading;
    el.chooseFilesButton.disabled = state.uploading;
    el.chooseFolderButton.disabled = state.uploading;
    el.fileQueue.querySelectorAll('.queue-item__remove').forEach((button) => {
      const label = state.uploading ? '取消发送' : `移除 ${button.dataset.fileName}`;
      button.setAttribute('aria-label', label);
      button.title = label;
      button.classList.toggle('is-cancel-transfer', state.uploading);
    });
  }

  function sendTransfer() {
    if (state.uploading || !state.targetId || !state.files.length) return;
    const form = new FormData();
    form.append('target_id', state.targetId);
    state.files.forEach((item) => {
      form.append('files', item.file, item.file.name);
      form.append('paths', item.path);
    });

    state.uploading = true;
    updateSendButton();
    el.transferProgress.hidden = false;
    el.transferProgress.classList.remove('is-processing');
    el.progressLabel.textContent = '正在建立传输';
    setProgress(0);

    const started = performance.now();
    const xhr = new XMLHttpRequest();
    state.activeRequest = xhr;
    xhr.open('POST', '/api/transfers');
    xhr.setRequestHeader('X-Device-ID', state.identity.id);
    xhr.setRequestHeader('X-Device-Secret', state.identity.secret);
    xhr.upload.onprogress = (event) => {
      if (!event.lengthComputable) return;
      const percent = Math.min(100, Math.round((event.loaded / event.total) * 100));
      const elapsed = Math.max((performance.now() - started) / 1000, 0.1);
      el.progressLabel.textContent = percent >= 100
        ? '上传完成，正在保存文件'
        : `正在发送 · ${formatBytes(event.loaded / elapsed)}/s`;
      setProgress(percent);
    };
    xhr.upload.onload = () => {
      setProgress(100);
      el.transferProgress.classList.add('is-processing');
      el.progressLabel.textContent = '上传完成，正在保存文件';
      el.progressValue.textContent = '保存中';
    };
    xhr.onload = () => {
      state.uploading = false;
      state.activeRequest = null;
      el.transferProgress.classList.remove('is-processing');
      if (xhr.status === 201) {
        setProgress(100);
        el.progressLabel.textContent = '发送完成';
        const target = state.devices.find((device) => device.id === state.targetId);
        toast(`已发送至 ${target ? target.name : '目标设备'}`, 'success');
        state.files = [];
        renderQueue();
        setTimeout(() => { el.transferProgress.hidden = true; }, 1000);
      } else {
        const detail = parseJson(xhr.responseText);
        failTransfer(detail.error || `发送失败 (${xhr.status})`);
      }
      updateSendButton();
    };
    xhr.onerror = () => {
      state.uploading = false;
      state.activeRequest = null;
      el.transferProgress.classList.remove('is-processing');
      failTransfer('网络连接中断，文件未发送');
      updateSendButton();
    };
    xhr.onabort = () => {
      state.uploading = false;
      state.activeRequest = null;
      el.transferProgress.classList.remove('is-processing');
      el.progressLabel.textContent = '发送已取消';
      el.progressValue.textContent = '已取消';
      toast('已取消发送', 'success');
      updateSendButton();
      setTimeout(() => { if (!state.uploading) el.transferProgress.hidden = true; }, 1000);
    };
    xhr.send(form);
  }

  function cancelTransfer() {
    if (!state.uploading || !state.activeRequest) return;
    el.cancelTransferButton.disabled = true;
    el.progressLabel.textContent = '正在取消发送';
    state.activeRequest.abort();
    el.cancelTransferButton.disabled = false;
  }

  function failTransfer(message) {
    el.transferProgress.classList.remove('is-processing');
    el.progressLabel.textContent = '发送失败';
    el.transferProgress.hidden = false;
    toast(message, 'error');
  }

  function setProgress(percent) {
    el.progressValue.textContent = `${percent}%`;
    el.progressBar.style.width = `${percent}%`;
  }

  async function refreshInbox(showToast = false) {
    if (!state.identity) return;
    try {
      const response = await api('/api/inbox');
      const inbox = await response.json();
      const signature = JSON.stringify(inbox);
      if (signature !== state.inboxSignature) {
        state.inbox = inbox;
        state.inboxSignature = signature;
        renderInbox();
      }
    } catch (error) {
      setOnline(false);
      if (showToast) toast(error.message, 'error');
    }
  }

  function renderInbox() {
    el.inboxList.replaceChildren();
    state.inbox.forEach((transfer, index) => {
      const card = document.createElement('article');
      card.className = 'transfer-card';
      card.style.animationDelay = `${Math.min(index * 65, 390)}ms`;
      const header = document.createElement('div');
      header.className = 'transfer-card__header';
      const symbol = document.createElement('span');
      symbol.className = 'device-card__icon';
      symbol.innerHTML = icons.computer;
      const sender = document.createElement('div');
      sender.className = 'transfer-card__sender';
      const title = document.createElement('strong');
      title.textContent = `来自 ${transfer.sender_name}`;
      const meta = document.createElement('span');
      meta.textContent = `${formatDate(transfer.created_at)} · ${transfer.files.length} 个文件 · ${formatBytes(transfer.total_size)}`;
      sender.append(title, meta);
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'icon-button';
      remove.setAttribute('aria-label', '删除这批文件');
      remove.title = '删除这批文件';
      remove.innerHTML = icons.trash;
      remove.addEventListener('click', () => deleteTransfer(transfer));
      header.append(symbol, sender, remove);

      const files = document.createElement('div');
      files.className = 'transfer-card__files';
      transfer.files.forEach((file) => {
        const row = document.createElement('div');
        row.className = 'received-file';
        const copy = document.createElement('div');
        copy.className = 'received-file__copy';
        const name = document.createElement('strong');
        name.textContent = file.path;
        const size = document.createElement('span');
        size.textContent = formatBytes(file.size);
        copy.append(name, size);
        const download = document.createElement('a');
        download.className = 'download-button';
        download.textContent = '下载';
        download.href = downloadUrl(transfer.id, file.id);
        download.setAttribute('download', file.name);
        row.append(copy, download);
        files.appendChild(row);
      });
      card.append(header, files);
      el.inboxList.appendChild(card);
    });
    el.inboxEmpty.hidden = state.inbox.length > 0;
    updateInboxBadge();
  }

  function downloadUrl(transferId, fileId) {
    const params = new URLSearchParams({ device_id: state.identity.id, secret: state.identity.secret });
    return `/api/transfers/${transferId}/files/${fileId}?${params}`;
  }

  async function deleteTransfer(transfer) {
    if (!confirm(`确定删除来自“${transfer.sender_name}”的这批文件吗？此操作会删除磁盘中的文件。`)) return;
    try {
      await api(`/api/transfers/${transfer.id}`, { method: 'DELETE' });
      toast('文件已删除', 'success');
      await refreshInbox();
    } catch (error) { toast(error.message, 'error'); }
  }

  function updateInboxBadge() {
    let viewed = [];
    try { viewed = JSON.parse(localStorage.getItem(VIEWED_KEY) || '[]'); } catch (_error) {}
    const unseen = state.inbox.filter((item) => !viewed.includes(item.id)).length;
    el.inboxBadge.hidden = unseen === 0;
    el.inboxBadge.textContent = unseen > 99 ? '99+' : String(unseen);
  }

  function markInboxViewed() {
    localStorage.setItem(VIEWED_KEY, JSON.stringify(state.inbox.map((item) => item.id).slice(0, 200)));
    updateInboxBadge();
  }

  function switchView(name) {
    el.viewSwitcher.dataset.activeView = name;
    el.viewButtons.forEach((button) => button.classList.toggle('is-active', button.dataset.view === name));
    el.viewPanels.forEach((panel) => {
      const active = panel.dataset.viewPanel === name;
      panel.hidden = !active;
      panel.classList.toggle('is-active', active);
    });
    history.replaceState(null, '', `#${name}`);
    if (name === 'inbox') {
      refreshInbox().then(markInboxViewed);
    }
  }

  function openNameModal() {
    el.nameInput.value = state.identity ? state.identity.name : '';
    el.unpairButton.hidden = !state.identity || state.identity.origin !== 'remote';
    el.nameModal.hidden = false;
    requestAnimationFrame(() => el.nameInput.focus());
  }

  function closeNameModal() {
    el.nameModal.classList.add('is-leaving');
    setTimeout(() => {
      el.nameModal.hidden = true;
      el.nameModal.classList.remove('is-leaving');
    }, 210);
  }

  async function saveName() {
    const name = el.nameInput.value.trim();
    if (!name) return el.nameInput.focus();
    try {
      const response = await api('/api/device', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name }),
      });
      const result = await response.json();
      state.identity.name = result.name;
      localStorage.setItem(STORAGE_KEY, JSON.stringify(state.identity));
      el.deviceName.textContent = result.name;
      closeNameModal();
      toast('设备名称已更新', 'success');
    } catch (error) { toast(error.message, 'error'); }
  }

  async function cancelPairing() {
    if (!state.identity || state.identity.origin !== 'remote') return;
    if (!window.confirm('取消后，此设备需要重新输入配对码才能连接。确定取消配对吗？')) return;

    el.unpairButton.disabled = true;
    el.unpairButton.textContent = '正在取消';
    try {
      await api('/api/pairing', { method: 'DELETE' });
      clearInterval(state.pollTimer);
      state.pollTimer = null;
      state.identity = null;
      state.devices = [];
      state.devicesSignature = '';
      state.inbox = [];
      state.inboxSignature = '';
      localStorage.removeItem(STORAGE_KEY);
      el.nameModal.hidden = true;
      openPairingModal();
    } catch (error) {
      toast(error.message || '无法取消配对', 'error');
    } finally {
      el.unpairButton.disabled = false;
      el.unpairButton.textContent = '取消配对';
    }
  }

  function openPairingModal(message = '') {
    document.body.classList.add('is-pairing');
    document.documentElement.classList.remove('is-pairing-pending');
    el.pairingError.hidden = !message;
    el.pairingError.textContent = message;
    el.pairingInput.value = '';
    el.pairingModal.hidden = false;
    requestAnimationFrame(() => el.pairingInput.focus());
  }

  function closePairingModal() {
    document.body.classList.remove('is-pairing');
    document.documentElement.classList.remove('is-pairing-pending');
    el.pairingModal.classList.add('is-leaving');
    setTimeout(() => {
      el.pairingModal.hidden = true;
      el.pairingModal.classList.remove('is-leaving');
    }, 210);
  }

  async function submitPairing() {
    const code = el.pairingInput.value.replace(/\D/g, '');
    if (code.length !== 6) {
      el.pairingError.textContent = '请输入完整的六位配对码';
      el.pairingError.hidden = false;
      return el.pairingInput.focus();
    }
    el.pairingSubmitButton.disabled = true;
    el.pairingSubmitButton.textContent = '正在配对';
    try {
      await register(code);
      closePairingModal();
      await activateSession();
      toast('远程设备配对成功', 'success');
    } catch (error) {
      el.pairingError.textContent = error.message || '配对失败';
      el.pairingError.hidden = false;
      el.pairingInput.select();
    } finally {
      el.pairingSubmitButton.disabled = false;
      el.pairingSubmitButton.textContent = '连接';
    }
  }

  async function rotatePairing() {
    el.rotatePairingButton.classList.add('is-spinning');
    try {
      const response = await api('/api/pairing/rotate', { method: 'POST' });
      const pairing = await response.json();
      el.pairingCode.textContent = `${pairing.code.slice(0, 3)} ${pairing.code.slice(3)}`;
      el.pairingCode.dataset.code = pairing.code;
      el.pairingExpiry.textContent = '10 分钟有效';
      toast('已更换配对码', 'success');
    } catch (error) {
      toast(error.message, 'error');
    } finally {
      setTimeout(() => el.rotatePairingButton.classList.remove('is-spinning'), 700);
    }
  }

  async function copyValue(value, successMessage) {
    if (!value) return;
    try {
      await navigator.clipboard.writeText(value);
    } catch (_error) {
      const input = document.createElement('input');
      input.value = value;
      document.body.appendChild(input);
      input.select();
      document.execCommand('copy');
      input.remove();
    }
    toast(successMessage, 'success');
  }

  async function copyConnectUrl() {
    await copyValue(el.connectUrl.dataset.url, '访问地址已复制');
  }

  async function copyRemoteUrl() {
    await copyValue(el.remoteUrl.dataset.url, '公网地址已复制');
  }

  function toast(message, type = '') {
    const item = document.createElement('div');
    item.className = `toast${type ? ` is-${type}` : ''}`;
    item.textContent = message;
    el.toastRegion.appendChild(item);
    setTimeout(() => {
      item.classList.add('is-leaving');
      setTimeout(() => item.remove(), 260);
    }, 3000);
  }

  function formatBytes(value) {
    const bytes = Number(value) || 0;
    if (bytes === 0) return '0 B';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
    const number = bytes / (1024 ** index);
    return `${number >= 100 || index === 0 ? number.toFixed(0) : number.toFixed(1)} ${units[index]}`;
  }

  function formatDate(value) {
    const date = new Date(value);
    if (Number.isNaN(date.valueOf())) return '时间未知';
    return new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }).format(date);
  }

  function parseJson(value) {
    try { return JSON.parse(value); } catch (_error) { return {}; }
  }

  function bindEvents() {
    el.viewButtons.forEach((button) => button.addEventListener('click', () => switchView(button.dataset.view)));
    el.refreshButton.addEventListener('click', () => refreshDevices(true));
    el.refreshInboxButton.addEventListener('click', () => refreshInbox(true));
    el.retryButton.addEventListener('click', initialize);
    el.identityButton.addEventListener('click', openNameModal);
    el.closeNameModal.addEventListener('click', closeNameModal);
    el.cancelNameButton.addEventListener('click', closeNameModal);
    el.saveNameButton.addEventListener('click', saveName);
    el.unpairButton.addEventListener('click', cancelPairing);
    el.nameInput.addEventListener('keydown', (event) => { if (event.key === 'Enter') saveName(); });
    el.nameModal.addEventListener('click', (event) => { if (event.target === el.nameModal) closeNameModal(); });
    el.copyUrlButton.addEventListener('click', copyConnectUrl);
    el.copyRemoteUrlButton.addEventListener('click', copyRemoteUrl);
    el.rotatePairingButton.addEventListener('click', rotatePairing);
    el.pairingSubmitButton.addEventListener('click', submitPairing);
    el.pairingInput.addEventListener('input', () => {
      el.pairingInput.value = el.pairingInput.value.replace(/\D/g, '').slice(0, 6);
      el.pairingError.hidden = true;
    });
    el.pairingInput.addEventListener('keydown', (event) => { if (event.key === 'Enter') submitPairing(); });
    el.chooseFilesButton.addEventListener('click', (event) => { event.stopPropagation(); el.fileInput.click(); });
    el.chooseFolderButton.addEventListener('click', (event) => { event.stopPropagation(); el.folderInput.click(); });
    el.dropzone.addEventListener('click', (event) => { if (event.target === el.dropzone) el.fileInput.click(); });
    el.dropzone.addEventListener('keydown', (event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); el.fileInput.click(); } });
    el.fileInput.addEventListener('change', () => { addFiles(el.fileInput.files); el.fileInput.value = ''; });
    el.folderInput.addEventListener('change', () => { addFiles(el.folderInput.files); el.folderInput.value = ''; });
    ['dragenter', 'dragover'].forEach((name) => el.dropzone.addEventListener(name, (event) => { event.preventDefault(); el.dropzone.classList.add('is-dragging'); }));
    ['dragleave', 'drop'].forEach((name) => el.dropzone.addEventListener(name, (event) => { event.preventDefault(); el.dropzone.classList.remove('is-dragging'); }));
    el.dropzone.addEventListener('drop', (event) => addFiles(event.dataTransfer.files));
    el.clearButton.addEventListener('click', () => { state.files = []; renderQueue(); });
    el.sendButton.addEventListener('click', sendTransfer);
    el.cancelTransferButton.addEventListener('click', cancelTransfer);
    window.addEventListener('beforeinstallprompt', (event) => {
      event.preventDefault();
      state.installPrompt = event;
      el.installButton.hidden = false;
    });
    el.installButton.addEventListener('click', async () => {
      if (!state.installPrompt) return;
      state.installPrompt.prompt();
      await state.installPrompt.userChoice;
      state.installPrompt = null;
      el.installButton.hidden = true;
    });
  }

  async function activateSession() {
    renderConnectUrl();
    await Promise.all([refreshDevices(), refreshInbox(), loadPairingInfo()]);
    clearInterval(state.pollTimer);
    state.pollTimer = setInterval(() => {
      if (state.uploading) {
        api('/api/device/heartbeat', {}, false).catch(() => {});
        return;
      }
      refreshDevices();
      refreshInbox();
      loadPairingInfo();
    }, POLL_MS);
  }

  async function initialize() {
    try {
      await loadStatus();
      await register();
      await activateSession();
      document.documentElement.classList.remove('is-pairing-pending');
      if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
    } catch (error) {
      if (error instanceof PairingRequiredError) {
        openPairingModal();
      } else {
        document.documentElement.classList.remove('is-pairing-pending');
        setOnline(false);
        toast(error.message || '无法连接屿你桥服务', 'error');
      }
    }
  }

  document.addEventListener('DOMContentLoaded', () => {
    cacheElements();
    bindEvents();
    switchView(location.hash === '#inbox' ? 'inbox' : 'send');
    initialize();
  });
})();
