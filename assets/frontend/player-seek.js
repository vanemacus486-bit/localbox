(() => {
  'use strict';

  const player = document.getElementById('play');
  const track = document.getElementById('ctrack');
  const media = player?.querySelector('.player-media');
  const hud = document.getElementById('playerHud');
  if (!media || track?.type !== 'range' || document.getElementById('player-seek-style')) return;

  const style = document.createElement('style');
  style.id = 'player-seek-style';
  style.textContent = `
    #play .player-media video.vp, #play #ctrack { touch-action: none; }
    #player-seek-preview {
      position: fixed; z-index: 5; transform: translate(-50%, -100%);
      display: grid; justify-items: center; gap: 4px; padding: 5px 7px;
      border: 1px solid #fff3; border-radius: 8px; background: #101419;
      color: #fff; pointer-events: none; white-space: nowrap;
      font: 12px/1.3 var(--mono, monospace); font-variant-numeric: tabular-nums;
    }
    #player-seek-preview [hidden], #player-seek-preview[hidden] { display: none; }
    #player-seek-preview canvas { width: 160px; max-width: calc(100vw - 32px); height: auto; border-radius: 4px; }
  `;
  document.head.append(style);

  const tooltip = document.createElement('div');
  tooltip.id = 'player-seek-preview';
  tooltip.hidden = true;
  tooltip.setAttribute('aria-hidden', 'true');
  const image = document.createElement('canvas');
  image.width = 160;
  image.height = 90;
  image.hidden = true;
  const time = document.createElement('span');
  tooltip.append(image, time);
  player.append(tooltip);

  const holdDelay = 350;
  const previewDelay = 160;
  const previewTimeout = 3000;
  let hold = null;
  let blockedClick = null;
  let drag = null;
  let preview = null;
  let failedSource = null;

  function currentVideo() {
    return player.classList.contains('on') && player.dataset.media === 'video'
      ? media.querySelector('video.vp') : null;
  }

  function sourceOf(video) {
    return {video, url: video.src || video.currentSrc, item: video.dataset.aid};
  }

  function isCurrent(source) {
    return currentVideo() === source.video && source.video.dataset.aid === source.item
      && (source.video.src || source.video.currentSrc) === source.url;
  }

  function finishHold(cancelled = false) {
    if (!hold) return;
    const gesture = hold;
    hold = null;
    clearTimeout(gesture.timer);
    const {video} = gesture.source;
    if (gesture.rate !== undefined && video.dataset.aid === gesture.source.item && video.playbackRate === 2) {
      video.playbackRate = gesture.rate;
    }
    if (cancelled || gesture.rate !== undefined) blockedClick = gesture;
    if (cancelled && video.hasPointerCapture(gesture.id)) video.releasePointerCapture(gesture.id);
  }

  player.addEventListener('pointerdown', event => {
    if (!event.isPrimary || event.button !== 0 || hold) return;
    blockedClick = null;
    const video = currentVideo();
    if (!video || event.target !== video || video.readyState < 2 || !video.videoWidth) return;
    const gesture = hold = {
      id: event.pointerId, x: event.clientX, y: event.clientY, source: sourceOf(video)
    };
    gesture.timer = setTimeout(() => {
      if (hold !== gesture || !isCurrent(gesture.source) || document.hidden) return;
      gesture.rate = video.playbackRate;
      video.playbackRate = 2;
      try { video.setPointerCapture(gesture.id); } catch (_) { /* The pointer may already be gone. */ }
    }, holdDelay);
  }, true);

  // Let the existing video click handler run for a tap, including its normal play fallback.
  player.addEventListener('click', event => {
    if (!blockedClick || !event.detail || (event.pointerId > 0 && event.pointerId !== blockedClick.id)
      || (event.target !== player && !event.target.matches('video.vp'))) return;
    blockedClick = null;
    event.preventDefault();
    event.stopImmediatePropagation();
  }, true);
  media.addEventListener('contextmenu', event => {
    if (event.pointerType === 'touch' && (hold || blockedClick) && event.target.matches('video.vp')) {
      event.preventDefault();
    }
  });

  const canSeek = video => video && !track.disabled && !hud?.hidden
    && Number.isFinite(video.duration) && video.duration > 0;

  function timestamp(seconds) {
    const ms = Math.round(seconds * 1000);
    const minutes = Math.floor(ms / 60000);
    const remainder = String(Math.floor(ms / 1000) % 60).padStart(2, '0');
    return `${minutes}:${remainder}.${String(ms % 1000).padStart(3, '0')}`;
  }

  function paintTrack(fraction) {
    track.valueAsNumber = Number(track.min) + fraction * (Number(track.max) - Number(track.min));
    track.style.setProperty('--p', `${fraction * 100}%`);
  }

  function releaseDecoder(state) {
    clearTimeout(state.timer);
    if (!state.decoder) return;
    state.decoder.removeAttribute('src');
    state.decoder.load();
    state.decoder = null;
  }

  function hidePreview() {
    if (!preview) return;
    const state = preview;
    preview = null;
    releaseDecoder(state);
    tooltip.hidden = true;
    image.hidden = true;
  }

  function failPreview(state) {
    if (state !== preview) return;
    failedSource = state.source;
    releaseDecoder(state);
    image.hidden = true;
  }

  function updateFrame(state) {
    const decoder = state.decoder;
    if (preview !== state || !decoder || !isCurrent(state.source) || decoder.readyState < 1 || decoder.seeking) return;
    const end = Math.max(0, decoder.duration - 0.04);
    const target = Math.min(Math.max(0.04, state.target), end);
    if (!Number.isFinite(target)) return failPreview(state);
    if (Math.abs(decoder.currentTime - target) > 0.01) {
      clearTimeout(state.timer);
      state.timer = setTimeout(() => failPreview(state), previewTimeout);
      try { decoder.currentTime = target; } catch (_) { failPreview(state); }
      return;
    }
    if (decoder.readyState < 2 || !decoder.videoWidth) return;
    try {
      const context = image.getContext('2d');
      const scale = Math.min(image.width / decoder.videoWidth, image.height / decoder.videoHeight);
      const width = decoder.videoWidth * scale;
      const height = decoder.videoHeight * scale;
      context.clearRect(0, 0, image.width, image.height);
      context.drawImage(decoder, (image.width - width) / 2, (image.height - height) / 2, width, height);
    } catch (_) { return failPreview(state); }
    clearTimeout(state.timer);
    image.hidden = false;
  }

  function loadPreview(state) {
    if (preview !== state || !isCurrent(state.source)) return;
    const {video, url} = state.source;
    if (!/^(https?:|blob:|file:|data:)/.test(url) || video.srcObject
      || (failedSource && isCurrent(failedSource))) return;
    // Keep buffering playback ahead of the optional preview request.
    if (video.readyState < (video.paused ? 2 : 3)) return;
    const decoder = state.decoder = document.createElement('video');
    decoder.preload = 'metadata';
    decoder.muted = true;
    decoder.playsInline = true;
    for (const name of ['loadedmetadata', 'loadeddata', 'seeked']) {
      decoder.addEventListener(name, () => updateFrame(state));
    }
    decoder.addEventListener('error', () => failPreview(state));
    state.timer = setTimeout(() => failPreview(state), previewTimeout);
    decoder.src = url;
  }

  function showPreview(clientX, video) {
    const rect = track.getBoundingClientRect();
    if (!canSeek(video) || !rect.width || !rect.height) return;
    const fraction = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
    const seconds = video.duration * fraction;
    if (preview && !isCurrent(preview.source)) hidePreview();
    if (!preview) {
      const state = preview = {source: sourceOf(video)};
      state.timer = setTimeout(() => loadPreview(state), previewDelay);
    }
    const target = Math.round(seconds * 2) / 2;
    if (preview.target !== target) {
      image.hidden = true;
      preview.target = target;
      updateFrame(preview);
    }
    const inset = Math.min(90, window.innerWidth / 2);
    tooltip.style.left = `${Math.max(inset, Math.min(window.innerWidth - inset, rect.left + rect.width * fraction))}px`;
    tooltip.style.top = `${rect.top - 6}px`;
    time.textContent = timestamp(seconds);
    tooltip.hidden = false;
    return fraction;
  }

  function restoreTrack() {
    if (drag && isCurrent(drag.source)) paintTrack(drag.fraction);
  }

  function finishDrag(event) {
    if (!drag) return;
    const gesture = drag;
    drag = null;
    const {video} = gesture.source;
    video.removeEventListener('timeupdate', restoreTrack);
    if (isCurrent(gesture.source) && canSeek(video)) {
      if (event) {
        const fraction = showPreview(event.clientX, video);
        if (fraction !== undefined) video.currentTime = fraction * video.duration;
      }
      paintTrack(video.currentTime / video.duration);
    }
    if (!event || event.pointerType !== 'mouse' || !track.matches(':hover')) hidePreview();
    if (track.hasPointerCapture(gesture.id)) track.releasePointerCapture(gesture.id);
  }

  track.addEventListener('pointerdown', event => {
    if (!event.isPrimary || event.button !== 0 || drag) return;
    const video = currentVideo();
    const fraction = showPreview(event.clientX, video);
    if (fraction === undefined) return;
    event.preventDefault();
    track.focus({preventScroll: true});
    drag = {id: event.pointerId, source: sourceOf(video), fraction};
    paintTrack(fraction);
    video.addEventListener('timeupdate', restoreTrack);
    try { track.setPointerCapture(event.pointerId); } catch (_) { /* Window listeners still track the gesture. */ }
  });
  track.addEventListener('pointermove', event => {
    if (!drag && (event.pointerType === 'mouse' || event.pointerType === 'pen') && !event.buttons) {
      showPreview(event.clientX, currentVideo());
    }
  });
  track.addEventListener('pointerleave', () => { if (!drag) hidePreview(); });

  window.addEventListener('pointermove', event => {
    if (hold?.id === event.pointerId && hold.rate === undefined
      && (event.target !== hold.source.video || Math.hypot(event.clientX - hold.x, event.clientY - hold.y) > 12)) {
      finishHold(true);
    }
    if (drag?.id !== event.pointerId || !isCurrent(drag.source)) return;
    const fraction = showPreview(event.clientX, drag.source.video);
    if (fraction === undefined) return finishDrag();
    drag.fraction = fraction;
    paintTrack(fraction);
  }, true);

  function releasePointer(event) {
    const cancelled = event.type !== 'pointerup';
    if (hold?.id === event.pointerId) finishHold(cancelled);
    if (drag?.id === event.pointerId) finishDrag(cancelled ? undefined : event);
  }
  for (const name of ['pointerup', 'pointercancel', 'lostpointercapture']) {
    window.addEventListener(name, releasePointer, true);
  }

  function reset() {
    finishHold(true);
    finishDrag();
    hidePreview();
  }
  for (const name of ['bridge:playchange', 'bridge:playclose']) {
    document.addEventListener(name, () => { reset(); failedSource = null; });
  }
  document.addEventListener('fullscreenchange', reset);
  document.addEventListener('visibilitychange', () => { if (document.hidden) reset(); });
  window.addEventListener('blur', reset);
  window.addEventListener('pagehide', reset);
  const observer = new MutationObserver(() => {
    if (hold && !isCurrent(hold.source)) finishHold(true);
    if (drag && (!isCurrent(drag.source) || !canSeek(drag.source.video))) finishDrag();
    if (preview && (!isCurrent(preview.source) || !canSeek(preview.source.video))) hidePreview();
  });
  observer.observe(player, {attributes: true, attributeFilter: ['data-media', 'class']});
  observer.observe(track, {attributes: true, attributeFilter: ['disabled']});
  if (hud) observer.observe(hud, {attributes: true, attributeFilter: ['hidden']});
  observer.observe(media, {childList: true, subtree: true, attributes: true, attributeFilter: ['src', 'data-aid']});
})();
