(() => {
  'use strict';
  if (window.playerFrame) return;

  function mount() {
    const player = document.getElementById('play');
    const media = player?.querySelector('.player-media');
    const actions = player?.querySelector('#playerMore .pbody #plopen')?.closest('.psec');
    if (!media || !actions || window.playerFrame) return;

    const style = document.createElement('style');
    style.textContent = `
      #playerMore .player-frame-actions { margin-top: 8px; }
      #playerMore .player-frame-actions button[aria-disabled="true"] { opacity: .55; }
      #playerFramePreview {
        box-sizing: border-box; width: max-content; max-width: min(94vw, 760px);
        max-height: 94dvh; overflow: auto; margin: auto; padding: 16px;
        background: #171719; color: #f4f4f5; border: 1px solid #45454b;
        border-radius: 12px; font: 14px/1.4 system-ui, sans-serif;
      }
      #playerFramePreview::backdrop { background: rgb(0 0 0 / .72); }
      #playerFramePreview h2 { margin: 0 0 10px; font-size: 15px; }
      #playerFramePreview img {
        display: block; margin: auto; max-width: 100%; max-height: 66dvh;
        width: auto; height: auto; object-fit: contain;
      }
      #playerFramePreview footer { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
      #playerFramePreview input {
        padding: 6px 12px; border: 1px solid #505057; border-radius: 6px;
        background: #2a2a2e; color: inherit; font: inherit; cursor: pointer;
      }
      #playerFramePreview input:hover { background: #3a3a40; }
      #playerFramePreview [role="status"]:not(:empty) { margin-top: 8px; }
      #playerFrameNotice {
        position: fixed; z-index: 100; inset: auto 12px 18px; width: fit-content;
        margin: auto; padding: 8px 12px; border-radius: 8px;
        background: #232326; color: #f4f4f5; font: 13px system-ui, sans-serif;
        pointer-events: none;
      }
      #playerFrameNotice:empty { display: none; }
    `;
    document.head.append(style);

    const row = document.createElement('div');
    row.className = 'two player-frame-actions';
    row.innerHTML = '<button type="button" id="plpip">画中画</button>' +
      '<button type="button" id="plsnapshot" aria-haspopup="dialog">截图 PNG</button>';
    actions.querySelector('#plopen').closest('.two').after(row);
    const [pipButton, snapshotButton] = row.children;
    const notice = document.createElement('div');
    notice.id = 'playerFrameNotice';
    notice.setAttribute('role', 'status');
    player.append(notice);

    const preview = document.createElement('dialog');
    preview.id = 'playerFramePreview';
    preview.setAttribute('aria-labelledby', 'playerFrameTitle');
    // The player gives native input controls their own keyboard handling.
    preview.innerHTML = `
      <h2 id="playerFrameTitle">当前帧 · PNG</h2>
      <img alt="当前视频帧">
      <footer>
        <input type="button" value="保存 PNG" autofocus>
        <input type="button" value="复制 PNG">
        <input type="button" value="关闭预览">
      </footer>
      <div role="status"></div>`;
    player.append(preview);
    const image = preview.querySelector('img');
    const [saveButton, copyButton, closeButton] = preview.querySelectorAll('input');
    const previewStatus = preview.querySelector('[role="status"]');
    copyButton.hidden = !(navigator.clipboard?.write && window.ClipboardItem);

    let workId;
    let generation = 0;
    let encoding;
    let capture;
    let pipRequest;
    let pipOwner;
    let noticeTimer;

    function videoNow() {
      if (!player.classList.contains('on')) return null;
      const video = media.querySelector('video.vp:not(.vplive)');
      return video && (workId === undefined || video.dataset.aid === workId) ? video : null;
    }

    function stillCurrent(frame) {
      const {video, source, input, stream, epoch} = frame;
      return epoch === generation && video === videoNow() && video.currentSrc === source &&
        video.getAttribute('src') === input && video.srcObject === stream;
    }

    function identify(video) {
      return {video, source: video.currentSrc, input: video.getAttribute('src'),
        stream: video.srcObject, epoch: generation};
    }

    function unavailable(video) {
      if (!player.classList.contains('on')) return '请先打开视频。';
      if (!video) {
        if (media.querySelector('iframe')) return '外部播放器不支持画中画或截图。';
        if (player.dataset.media === 'gallery') return '图文和实况不支持此操作。';
        return '当前视频尚未就绪。';
      }
      if (video.error) return '当前视频无法播放。';
      if (video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA || !video.videoWidth ||
          !video.videoHeight || getComputedStyle(video).visibility === 'hidden') {
        return '当前视频还没有可用画面。';
      }
      return '';
    }

    function pipUnavailable(video) {
      return unavailable(video) || (!document.pictureInPictureEnabled ||
        !video.requestPictureInPicture || video.disablePictureInPicture ? '当前环境不支持画中画。' : '');
    }

    function snapshotUnavailable(video) {
      return video?.seeking ? '定位完成后即可截图。' : unavailable(video);
    }

    function update() {
      const video = videoNow();
      const inPip = !!video && document.pictureInPictureElement === video;
      const pipReason = inPip ? '' : pipUnavailable(video);
      const snapshotReason = snapshotUnavailable(video);
      pipButton.textContent = inPip ? '退出画中画' : '画中画';
      pipButton.setAttribute('aria-pressed', String(inPip));
      pipButton.setAttribute('aria-disabled', String(!!pipReason || !!pipRequest));
      pipButton.title = pipReason || pipButton.textContent;
      snapshotButton.setAttribute('aria-disabled', String(!!snapshotReason || !!encoding));
      snapshotButton.title = snapshotReason || '截取当前视频帧';
    }

    function tell(message) {
      clearTimeout(noticeTimer);
      if (player.classList.contains('on')) {
        notice.textContent = message;
        noticeTimer = setTimeout(() => { notice.textContent = ''; }, 4000);
      } else if (typeof toast === 'function') {
        toast(message);
      }
      return false;
    }

    async function exitPip(video) {
      if (document.pictureInPictureElement !== video) return true;
      try {
        await document.exitPictureInPicture();
        return document.pictureInPictureElement !== video;
      } catch {
        return document.pictureInPictureElement !== video;
      }
    }

    async function pip() {
      if (pipRequest) return false;
      const video = videoNow();
      if (video && document.pictureInPictureElement === video) {
        return await exitPip(video) || tell('无法退出画中画，请用浮窗上的关闭按钮。');
      }
      const reason = pipUnavailable(video);
      if (reason) return tell(reason);
      const request = identify(video);
      pipRequest = request;
      update();
      try {
        // Request within the originating gesture, including in fullscreen.
        await video.requestPictureInPicture();
        if (!stillCurrent(request)) {
          await exitPip(video);
          return false;
        }
        if (document.pictureInPictureElement !== video) return tell('无法打开画中画。');
        pipOwner = request;
        return true;
      } catch (error) {
        if (!stillCurrent(request)) return false;
        if (document.fullscreenElement) return tell('画中画未能打开，请退出全屏后重试。');
        return tell(error.name === 'NotAllowedError' ? '请点按画中画按钮重试。' : '当前视频无法打开画中画。');
      } finally {
        pipRequest = null;
        update();
      }
    }

    function closePreview() {
      if (preview.open) preview.close();
      if (!capture) return;
      URL.revokeObjectURL(capture.url);
      image.removeAttribute('src');
      previewStatus.textContent = '';
      capture = null;
    }

    async function snapshot() {
      if (encoding) return false;
      const video = videoNow();
      const reason = snapshotUnavailable(video);
      if (reason) return tell(reason);
      const frame = identify(video);
      encoding = frame;
      update();
      const canvas = document.createElement('canvas');
      try {
        canvas.width = video.videoWidth;
        canvas.height = video.videoHeight;
        canvas.getContext('2d').drawImage(video, 0, 0);
        const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
        if (!stillCurrent(frame)) return false;
        if (!blob?.size || blob.type !== 'image/png') return tell('无法生成 PNG 截图。');
        closePreview();
        const filename = 'LocalBox-' + new Date().toISOString().replace(/[:.]/g, '-') + '.png';
        capture = {...frame, blob, filename, url: URL.createObjectURL(blob)};
        image.src = capture.url;
        preview.showModal();
        return true;
      } catch (error) {
        if (!stillCurrent(frame)) return false;
        closePreview();
        return tell(error.name === 'SecurityError' ? '视频源限制读取画面，无法截图。' : '无法生成 PNG 截图。');
      } finally {
        canvas.width = canvas.height = 0;
        if (encoding === frame) encoding = null;
        update();
      }
    }

    saveButton.onclick = () => {
      if (!capture || !stillCurrent(capture)) return;
      const link = document.createElement('a');
      link.href = capture.url;
      link.download = capture.filename;
      link.hidden = true;
      preview.append(link);
      link.click();
      link.remove();
    };
    copyButton.onclick = async () => {
      const frame = capture;
      if (!frame || !stillCurrent(frame)) return;
      previewStatus.textContent = '';
      try {
        await navigator.clipboard.write([new ClipboardItem({'image/png': frame.blob})]);
        if (capture === frame) previewStatus.textContent = '已复制 PNG';
      } catch {
        if (capture === frame) previewStatus.textContent = '复制失败，可尝试保存 PNG。';
      }
    };
    closeButton.onclick = closePreview;
    preview.addEventListener('cancel', event => {
      event.preventDefault();
      closePreview();
    });
    preview.addEventListener('keydown', event => {
      // Keep the preview's Escape and Tab inside the native modal.
      event.stopPropagation();
      if (event.key === 'Escape') {
        event.preventDefault();
        closePreview();
      }
    });

    function reconcile() {
      if (capture && !stillCurrent(capture)) closePreview();
      if (encoding && !stillCurrent(encoding)) encoding = null;
      if (pipOwner && !stillCurrent(pipOwner)) {
        const {video} = pipOwner;
        pipOwner = null;
        void exitPip(video);
      }
      update();
    }

    document.addEventListener('bridge:playchange', event => {
      workId = String(event.detail.id);
      generation++;
      notice.textContent = '';
      reconcile();
    });
    document.addEventListener('bridge:playclose', () => {
      generation++;
      notice.textContent = '';
      reconcile();
    });
    player.addEventListener('leavepictureinpicture', event => {
      if (pipOwner?.video === event.target) pipOwner = null;
      update();
    }, true);
    for (const type of ['loadeddata', 'loadstart', 'emptied', 'seeking', 'seeked', 'error', 'resize', 'enterpictureinpicture']) {
      media.addEventListener(type, reconcile, true);
    }
    const observer = new MutationObserver(reconcile);
    observer.observe(media, {childList: true, subtree: true, attributes: true,
      attributeFilter: ['src', 'data-aid', 'disablepictureinpicture']});
    observer.observe(player, {attributes: true, attributeFilter: ['class', 'data-media']});
    document.addEventListener('fullscreenchange', update);
    window.addEventListener('pagehide', () => {
      generation++;
      reconcile();
    });

    pipButton.onclick = pip;
    snapshotButton.onclick = snapshot;
    window.playerFrame = {pip, snapshot};
    update();
  }

  if (document.readyState === 'loading' && !document.getElementById('playerMore')) {
    document.addEventListener('DOMContentLoaded', mount, {once: true});
  } else {
    mount();
  }
})();
