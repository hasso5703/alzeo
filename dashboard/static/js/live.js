'use strict';
// Alzeo Live is optional. No worker, network read or microphone until its tab opens.
(() => {
  const host = document.getElementById('live-host');
  if (!host || typeof onShow !== 'function') return;
  let screen;
  onShow('live', () => {
    if (!screen) {
      try {
        const template = document.getElementById('live-screen');
        const root = host.shadowRoot || host.attachShadow({ mode: 'open' });
        root.replaceChildren(template.content.cloneNode(true));
        screen = build(root);
      } catch {
        const retry = document.createElement('button');
        retry.textContent = /^fr\b/i.test(navigator.language) ? 'Recharger Alzeo Live' : 'Reload Alzeo Live';
        retry.onclick = () => location.reload();
        (host.shadowRoot || host).replaceChildren(retry);
      }
    }
    if (activeView === 'live') screen?.show();
  });
  onHide('live', () => screen?.hide());

  function build(root) {
    const surface = root.querySelector('.surface');
    let visible = false,
      animation = 0,
      settings = null,
      run = null,
      releasing = null,
      reviewTurn = null,
      preparing = null,
      cycle = 0,
      pollTimer = 0,
      sample = null;
    const capabilities = { enabled: false };
    const projects = root.querySelector('#project');
    const archive = root.querySelector('#archive'),
      summary = root.querySelector('#summary');
    const button = (text, action, style = 'secondary') => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = style;
      b.textContent = text;
      b.onclick = action;
      return b;
    };
    const node = (tag, text = '', style = '') => {
      const el = document.createElement(tag);
      el.className = style;
      el.textContent = text;
      return el;
    };
    async function request(op, data = {}) {
      const res = await postJSON('/api/live', { op, ...data });
      if (!res.ok) throw Error(res.out.error || 'unavailable');
      return res.out;
    }

    const $ = (s) => root.querySelector(s),
      go = $('#go'),
      events = $('#events'),
      state = $('#state'),
      draft = $('#draft'),
      info = $('#info'),
      statusLine = $('#status'),
      micToggle = $('#mic-toggle'),
      meter = $('#meter div');
    const canvas = $('#wave'),
      c = canvas.getContext('2d'),
      reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
    let active = null,
      micPower = 0,
      outPower = 0,
      volume = 0,
      lastPaint = 0;
    const langSelect = $('#lang'),
      speaker = $('#speaker'),
      micChoice = $('#mic-choice'),
      checkMic = $('#check-mic'),
      prefs = $('#prefs');
    const profiles = {
      en: { name: 'English', voices: ['af_heart', 'am_michael', 'bf_emma', 'bm_george'] },
      fr: { name: 'Français', voices: ['ff_siwis'] },
      es: { name: 'Español', voices: ['ef_dora', 'em_alex'] },
      it: { name: 'Italiano', voices: ['if_sara', 'im_nicola'] },
      pt: { name: 'Português', voices: ['pf_dora', 'pm_alex'] },
      hi: { name: 'हिन्दी', voices: ['hf_alpha', 'hm_omega'] },
    };
    const ui = (fr, en) => (langSelect.value === 'fr' ? fr : en);
    const storePref = (key, val) => {
      try {
        localStorage.setItem('alzeo.voice.' + key, val);
      } catch {}
    };
    const getPref = (key) => {
      try {
        return localStorage.getItem('alzeo.voice.' + key);
      } catch {
        return null;
      }
    };
    const usable = () => window.isSecureContext && !!navigator.mediaDevices?.getUserMedia;
    const currentLang = () => (Object.hasOwn(profiles, langSelect.value) ? langSelect.value : 'fr');
    const option = (s, v) => new Option(s, v);

    function micReason(error) {
      if (!window.isSecureContext)
        return ui(
          'Ouvre cette page en HTTPS ou sur localhost pour utiliser le micro.',
          'Open this page over HTTPS or localhost to use your microphone.',
        );
      if (!navigator.mediaDevices?.getUserMedia)
        return ui(
          'Ce navigateur ne donne pas accès au micro sur cette page.',
          'This browser doesn’t allow microphone access on this page.',
        );
      const name = error?.name;
      // Chrome reports an OS-level block as NotAllowedError "Permission denied by system".
      if (name === 'NotAllowedError')
        return /system/i.test(error.message || '')
          ? ui(
              'Le système bloque le micro pour ce navigateur. Autorise-le dans les réglages de confidentialité, puis réessaie.',
              'Your system blocks the mic for this browser. Allow it in privacy settings, then try again.',
            )
          : ui(
              'Accès au micro refusé. Autorise-le via l’icône de la barre d’adresse, puis réessaie.',
              'Microphone access denied. Allow it from the address bar icon, then try again.',
            );
      if (name === 'SecurityError')
        return ui(
          'Le micro est bloqué pour cette page par le navigateur.',
          'The browser blocks the mic for this page.',
        );
      if (name === 'OverconstrainedError' || name === 'NotFoundError')
        // the DGX Spark has no microphone of its own: a browser on its screen needs one plugged in (live_reach.py)
        return settings?.reach?.box_mic === false
          ? ui(
              'Micro introuvable. Si tu es sur le Spark lui-même : il n’a pas de micro intégré, branche un casque, un micro ou une webcam USB.',
              'Microphone not found. If you are on the Spark itself: it has no built-in microphone, plug in a USB headset, microphone or webcam.',
            )
          : ui(
              'Micro introuvable. Vérifie le branchement ou choisis un autre micro.',
              'Microphone not found. Check the connection or choose another input.',
            );
      if (name === 'NotReadableError' || name === 'AbortError')
        return ui(
          'Ce micro est indisponible. Ferme les applications qui l’utilisent ou choisis-en un autre.',
          'Microphone unavailable. Close apps using it or choose another input.',
        );
      return ui(
        'Vérifie le micro et les réglages audio de ton navigateur.',
        'Check your microphone and your browser’s audio settings.',
      );
    }
    function selectLanguage() {
      surface.lang = currentLang() === 'fr' ? 'fr' : 'en';
      labels();
      draft.lang = currentLang();
      for (const o of langSelect.options) {
        o.lang = o.value;
        o.text =
          profiles[o.value].name +
          (['fr', 'en'].includes(o.value) ? '' : ui(' · Expérimental', ' · Experimental'));
      }
      $('#mode').textContent = $('#timing').textContent = $('#preview-help').textContent = '';
      $('#beta').textContent = ui('Bêta', 'Beta');
      go.lastElementChild.textContent = ui('Démarrer', 'Start');
      langSelect.setAttribute('aria-label', ui('Langue de la conversation', 'Conversation language'));
      const title = ui('Réglages audio', 'Audio settings');
      $('#settings').setAttribute('aria-label', title);
      $('#settings').title = title;
      $('#pref-title').textContent = title;
      $('#pref-close').setAttribute('aria-label', ui('Fermer', 'Close'));
      $('#speaker-label').textContent = ui('Voix', 'Voice');
      $('#mic-label').textContent = ui('Microphone', 'Microphone');
      $('#level').setAttribute('aria-label', ui('Niveau du micro', 'Microphone level'));
      checkMic.textContent = ui('Tester le micro', 'Test microphone');
      state.textContent = '';
      draft.textContent = '';
      $('#status').textContent = ui('Micro coupé', 'Microphone off');
      info.textContent = '';
      const voices = profiles[currentLang()].voices;
      const list = voices.map((key) => {
        const region = key[0] === 'a' ? ' · US' : key[0] === 'b' ? ' · UK' : '';
        const name = key.slice(3);
        const display = name === 'siwis' ? 'Siwis' : name[0].toUpperCase() + name.slice(1);
        return option(display + region, key);
      });
      speaker.replaceChildren(...list);
      const favourite = getPref('voice.' + currentLang());
      speaker.value = voices.includes(favourite) ? favourite : voices[0];

      if (!usable()) info.textContent = micReason();
      resetHelp();
    }
    function audioOptions() {
      const device = micChoice.value;
      return {
        video: false,
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          channelCount: 1,
          ...(device ? { deviceId: { exact: device } } : {}),
        },
      };
    }
    let missingInput = false,
      inputList = 0,
      probe = null;
    async function microphones() {
      const ticket = ++inputList;
      let devices = [];
      if (usable())
        try {
          devices = (await navigator.mediaDevices.enumerateDevices()).filter(
            (d) =>
              d.kind === 'audioinput' &&
              d.deviceId &&
              d.deviceId !== 'default' &&
              d.deviceId !== 'communications',
          );
        } catch {}
      if (ticket !== inputList) return;
      const previous = micChoice.value || getPref('microphone') || '';
      const known = devices.length > 0 && devices.some((d) => d.label);
      const choices = [option(ui('Par défaut sur cet appareil', 'This device’s default'), '')];
      for (const [i, d] of devices.entries())
        choices.push(option(d.label || 'Microphone ' + (i + 1), d.deviceId));
      if (previous && !devices.some((d) => d.deviceId === previous)) {
        const missing = option(
          known ? ui('Entrée déconnectée', 'Input disconnected') : ui('Entrée enregistrée', 'Saved input'),
          previous,
        );
        missing.disabled = known;
        choices.push(missing);
        if (known) $('#mic-help').textContent = micReason({ name: 'NotFoundError' });
      }
      micChoice.replaceChildren(...choices);
      micChoice.value = previous;
      controls();
    }
    function resetHelp() {
      $('#mic-help').textContent = active
        ? ui(
            'Les réglages se changent entre deux conversations.',
            'You can change settings between conversations.',
          )
        : ui(
            'Parle pour vérifier le niveau. Pendant ce test, le son reste dans ton navigateur.',
            'Speak to check the level. This microphone test stays in your browser.',
          );
    }
    function controls() {
      const locked = !!active || !!probe || !!preparing || !!run?.active;
      langSelect.disabled = locked;
      $('#preview').disabled = locked;
      projects.disabled = locked;
      speaker.disabled = locked;
      micChoice.disabled = !!active || !!probe;
      checkMic.disabled = !!active || !usable() || (!probe && !!micChoice.selectedOptions[0]?.disabled);
      go.disabled =
        !!ending ||
        !!active?.closing ||
        !!active?.choosing ||
        (!active &&
          (!capabilities.enabled ||
            !usable() ||
            !!probe ||
            !!micChoice.selectedOptions[0]?.disabled ||
            !!preparing ||
            (!!run?.active && !canResume() && !['waiting', 'install'].includes(run?.stage))));
      const wasMissing = missingInput;
      missingInput = !active && !!micChoice.selectedOptions[0]?.disabled;
      const note = micReason({ name: 'NotFoundError' });
      if (missingInput) info.textContent = note;
      else if (wasMissing && info.textContent === note && usable()) info.textContent = '';
      $('#end-detached').disabled = !!ending;
      $('#review-detached').disabled = !!ending || !!probe || !!active;
    }
    function stopCheck() {
      const p = probe;
      if (!p) return;
      probe = null;
      cancelAnimationFrame(p.request);
      clearTimeout(p.timer);
      p.stream?.getTracks().forEach((t) => t.stop());
      p.input?.close().catch(() => {});
      $('#level').value = 0;
      checkMic.textContent = ui('Tester le micro', 'Test microphone');
      controls();
      $('#mic-help').textContent = p.heard
        ? ui('Le micro capte du son.', 'Sound detected.')
        : p.openedAt === undefined || performance.now() - p.openedAt < 250
          ? ui('Test annulé.', 'Test cancelled.')
          : ui(
              'Aucun son détecté. Vérifie le niveau d’entrée.',
              'No sound detected. Check your input level.',
            );
    }
    async function testMic() {
      stopPreview();
      if (probe) {
        stopCheck();
        return;
      }
      if (active) return;
      const p = (probe = {});
      controls();
      checkMic.textContent = ui('Arrêter le test', 'Stop test');
      $('#mic-help').textContent = ui(
        'Autorise le micro si le navigateur le demande.',
        'Allow microphone access if your browser asks.',
      );
      try {
        if (!usable()) throw Error('context');
        p.input = new AudioContext();
        await p.input.resume();
        if (p !== probe) return;
        p.stream = await navigator.mediaDevices.getUserMedia(audioOptions());
        if (p !== probe) {
          p.stream.getTracks().forEach((t) => t.stop());
          return;
        }
        const track = p.stream.getAudioTracks()[0];
        track.onended = () => {
          if (probe === p) stopCheck();
        };
        const analyser = p.input.createAnalyser();
        analyser.fftSize = 1024;
        p.source = p.input.createMediaStreamSource(p.stream);
        p.source.connect(analyser);
        p.openedAt = performance.now();
        const samples = new Float32Array(analyser.fftSize);
        const run = () => {
          if (probe !== p) return;
          analyser.getFloatTimeDomainData(samples);
          const level = Math.sqrt(samples.reduce((sum, v) => sum + v * v, 0) / samples.length);
          if (level > 0.007) p.heard = true;
          $('#level').value = Math.min(1, Math.sqrt(level * 6));
          p.request = requestAnimationFrame(run);
        };
        run();
        microphones();
        $('#mic-help').textContent =
          ui('Test local de cinq secondes', 'Five-second local test') +
          ' · ' +
          (track.label || micChoice.selectedOptions[0].textContent);
        p.timer = setTimeout(() => {
          if (probe === p) stopCheck();
        }, 5000);
      } catch (e) {
        if (p === probe) {
          stopCheck();
          $('#mic-help').textContent = micReason(e);
        }
      }
    }
    function setupChoices() {
      for (const [key, p] of Object.entries(profiles)) langSelect.add(option(p.name, key));
      const locale = navigator.language.split('-')[0].toLowerCase();
      const preferred = getPref('language') || locale;
      langSelect.value = Object.hasOwn(profiles, preferred) ? preferred : 'en';
      selectLanguage();
      controls();
      microphones();
      langSelect.onchange = () => {
        clearNotice();
        storePref('language', currentLang());
        selectLanguage();
        microphones();
        drawStatus();
      };
      speaker.onchange = () => {
        stopPreview();
        storePref('voice.' + currentLang(), speaker.value);
      };
      $('#settings').onclick = () => {
        controls();
        resetHelp();
        prefs.showModal();
        microphones();
      };
      micChoice.onchange = () => {
        storePref('microphone', micChoice.value);
        info.textContent = '';
        resetHelp();
        controls();
      };
      checkMic.onclick = testMic;
      prefs.onclose = () => {
        stopCheck();
        stopPreview();
        controls();
      };
      prefs.onclick = (e) => {
        if (e.target === prefs) {
          const r = prefs.getBoundingClientRect();
          if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)
            prefs.close();
        }
      };
      navigator.mediaDevices?.addEventListener?.('devicechange', microphones);
    }

    function animate(now) {
      if (!visible) return;
      animation = requestAnimationFrame(animate);
      if (now - lastPaint < (reduce ? 110 : 26)) return;
      lastPaint = now;
      const w = canvas.clientWidth,
        h = canvas.clientHeight,
        px = Math.min(devicePixelRatio, 2);
      if (!w || !h) return;
      if (canvas.width !== Math.round(w * px) || canvas.height !== Math.round(h * px)) {
        canvas.width = Math.round(w * px);
        canvas.height = Math.round(h * px);
      }
      const a = active;
      outPower = 0;
      if (a?.analyser && a.out.state === 'running' && a.sources.size) {
        const ar = a.samples;
        a.analyser.getFloatTimeDomainData(ar);
        let e = 0;
        for (let i = 0; i < ar.length; i++) e += ar[i] * ar[i];
        outPower = Math.min(1, Math.sqrt(e / ar.length) * 7);
      }
      micPower *= 0.87;
      meter.style.transform = 'scaleX(' + Math.min(1, micPower * 1.35) + ')';
      const energy = Math.max(micPower, outPower * 0.74);
      volume += (energy - volume) * (energy > volume ? 0.45 : 0.14);
      const v = volume,
        t = reduce ? 2 : now / 1000,
        R = Math.min(w * 0.355, h * 0.396) * (1 + 0.105 * v + 0.018 * Math.sin(t * 1.8));
      c.setTransform(px, 0, 0, px, 0, 0);
      c.clearRect(0, 0, w, h);
      c.translate(w * 0.5, h * 0.5 + Math.sin(t * 1.25) * h * 0.016);
      const talking = a?.sources.size && !a?.listen,
        hue = talking ? 295 : a?.busy && !a?.listen ? 250 : a?.listen ? 284 : 268;
      let glow = c.createRadialGradient(0, 0, R * 0.2, 0, 0, R * 1.32);
      glow.addColorStop(0, 'hsla(' + hue + ',95%,67%,.21)');
      glow.addColorStop(0.6, 'hsla(' + hue + ',90%,68%,.08)');
      glow.addColorStop(1, 'hsla(' + hue + ',90%,55%,0)');
      c.fillStyle = glow;
      c.fillRect(-2 * R, -2 * R, 4 * R, 4 * R);
      c.save();
      c.beginPath();
      c.arc(0, 0, R, 0, Math.PI * 2);
      c.clip();
      let bg = c.createRadialGradient(R * -0.27, -R * 0.48, 0, 0, 0, R);
      bg.addColorStop(0, '#d7c7ff');
      bg.addColorStop(0.33, '#945aec');
      bg.addColorStop(0.66, '#5925c3');
      bg.addColorStop(0.92, '#321570');
      bg.addColorStop(1, '#1b1048');
      c.fillStyle = bg;
      c.fillRect(-R, -R, 2 * R, 2 * R);
      c.globalCompositeOperation = 'lighter';
      for (let n = 0; n < 5; n++) {
        const a = 1.256 * n + t * 0.45 + v * 0.45,
          b = R * (0.52 + 0.16 * Math.sin(n * 2 + t));
        const g = c.createRadialGradient(
          b * Math.cos(a),
          b * Math.sin(a),
          0,
          b * Math.cos(a),
          b * Math.sin(a),
          R * 0.91,
        );
        const col = n % 2 ? hue + 33 : hue - 38;
        g.addColorStop(0, 'hsla(' + col + ',92%,68%,.53)');
        g.addColorStop(0.53, 'hsla(' + col + ',80%,61%,.20)');
        g.addColorStop(1, 'hsla(' + col + ',85%,62%,0)');
        c.fillStyle = g;
        c.fillRect(-R, -R, 2 * R, 2 * R);
      }
      for (let n = 0; n < 3; n++) {
        c.save();
        c.rotate(0.34 * Math.sin(0.63 * t + n * 3) + 0.38 * n - 0.44);
        const phase = t * (1.21 + n * 0.22) + n * 2;
        for (let i = 0; i <= 30; i++) {
          const b = (i / 30) * 2 - 1;
          c.beginPath();
          for (let j = 0; j <= 96; j++) {
            let x = j / 48 - 1,
              edge = Math.sqrt(1 - x * x);
            const y =
              edge *
              (b * (0.5 + 0.24 * Math.cos(phase + x * 3)) +
                (1 - b * b * 0.65) *
                  ((0.26 + 0.37 * v) * Math.sin(phase + x * 3.1 + b * 0.8) +
                    (0.15 + 0.18 * v) * Math.cos(2.1 * phase + x * 5.2 - b)));
            c.lineTo(x * R, y * R);
          }
          c.lineWidth = 0.55 + v * 0.45;
          c.strokeStyle =
            'hsla(' +
            ([hue - 25, hue + 18, hue + 36][n] + b * 13) +
            ',84%,' +
            (n === 0 ? 68 : 60) +
            '%,' +
            (0.085 + 0.08 * (1 - Math.abs(b))) +
            ')';
          c.stroke();
        }
        c.restore();
      }
      c.globalCompositeOperation = 'source-over';
      const shell = c.createRadialGradient(-R * 0.22, -R * 0.39, R * 0.26, 0, 0, R);
      shell.addColorStop(0, '#ffffff00');
      shell.addColorStop(0.87, '#1e015217');
      shell.addColorStop(0.95, '#3b0d7e36');
      shell.addColorStop(1, '#d4b8ff6a');
      c.fillStyle = shell;
      c.fillRect(-R, -R, R * 2, R * 2);
      c.restore();
      const rim = c.createLinearGradient(-R, -R, R, R);
      rim.addColorStop(0, '#f5eaff');
      rim.addColorStop(0.44, '#e4caff65');
      rim.addColorStop(1, '#b89cfa');
      c.beginPath();
      c.arc(0, 0, R, 0, 2 * Math.PI);
      c.strokeStyle = rim;
      c.lineWidth = 1.2;
      c.stroke();
    }
    // The person's own mic switch (button or M key): off, Live hears nothing at all and keeps talking. The page keeps
    // sending its 32 ms frames, zeroed, so that the link stays alive and a sentence cut by the switch simply ends.
    function showMic(s) {
      const on = !!s && active === s && s.ready && !s.reviewOnly && !s.closing;
      micToggle.hidden = !on;
      micToggle.classList.toggle('off', on && !!s.micOff);
      micToggle.lastElementChild.textContent =
        on && s.micOff ? ui('Rétablir le micro', 'Turn mic on') : ui('Couper le micro', 'Mute mic');
      micToggle.title = on && s.micOff ? ui('Rétablir le micro (M)', 'Turn mic on (M)') : ui('Couper le micro (M)', 'Mute mic (M)');
    }
    // the switch outlives a reconnection of the same conversation: a person who muted is not heard again by surprise
    let mutedSession = null;
    function setMic(s, off, quiet = false) {
      if (!s || active !== s || !s.ready || s.reviewOnly || s.closing || s.choosing) return;
      s.micOff = off;
      mutedSession = off ? s.session : null;
      s.mic?.getAudioTracks().forEach((t) => {
        t.enabled = !off;
      });
      // the Spark drops a sentence the switch cut, and stops learning its silence
      tell(s, off ? 'mic:off' : 'mic:on');
      micPower = 0;
      showMic(s);
      refresh(s);
      // said once: the status line already says it when Live is idle
      const said = off
        ? ui('Micro coupé. Live ne t’entend plus.', 'Mic off. Live can’t hear you.')
        : ui('Micro rétabli. Live t’entend.', 'Mic on. Live can hear you.');
      const shown = off ? ui('Micro coupé', 'Mic off') : ui('Micro ouvert', 'Mic on');
      $('#mic-said').textContent = quiet || state.textContent === shown ? '' : said;
    }
    micToggle.addEventListener('click', () => setMic(active, !active?.micOff));
    document.addEventListener('keydown', (e) => {
      if (!visible || e.repeat || e.ctrlKey || e.metaKey || e.altKey || (e.key !== 'm' && e.key !== 'M')) return;
      const s = active;
      if (!s?.ready || s.reviewOnly || s.closing || s.choosing) return;
      // never behind a window: Live's dialogs (History, settings, End) or the cockpit's own overlays
      if (root.querySelector('dialog[open]') || document.querySelector('dialog[open], #scrim:not([hidden]), #viewer:not([hidden]), #menu:not([hidden])'))
        return;
      const at = root.activeElement || document.activeElement;
      if (at && (at.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(at.tagName))) return;
      e.preventDefault();
      setMic(s, !s.micOff);
    });
    const tell = (s, k) => {
      if (s.socket?.readyState === WebSocket.OPEN) {
        s.socket.send(k);
        return true;
      }
      return false;
    };
    const nearEnd = () => events.scrollHeight - events.clientHeight - events.scrollTop < 52;
    // While the person speaks, the quick recognizer's draft is written in their own bubble, dimmed and hidden from
    // screen readers; the final recognition then replaces it in that same bubble, or the bubble goes if nothing was said.
    function draftBubble(s, text) {
      if (!s.draftRow?.isConnected) {
        s.draftRow = row('msg you draft', '');
        s.draftRow.setAttribute('aria-hidden', 'true');
      }
      const follow = nearEnd();
      s.draftRow.textContent = text;
      if (follow) events.scrollTop = events.scrollHeight;
    }
    function dropDraft(s) {
      s.draftRow?.remove();
      s.draftRow = null;
    }
    function row(type, text) {
      const follow = nearEnd();
      $('#intro')?.remove();
      const el = document.createElement('div');
      el.className = type;
      if (type.startsWith('msg ')) {
        el.lang = currentLang();
        el.setAttribute('role', 'article');
      }
      el.textContent = text;
      events.append(el);
      while (events.children.length > 140) events.firstElementChild.remove();
      if (follow) events.scrollTop = events.scrollHeight;
      return el;
    }
    function refresh(s) {
      if (s.reviewOnly || active !== s || !s.ready || s.closing || s.choosing) return;
      $('#mode').textContent = s.voice
        ? ui('Mains libres', 'Hands-free')
        : ui('Réponses écrites', 'Text replies');
      state.textContent = s.pending.size
        ? ui('OpenCode attend ton accord', 'OpenCode needs your approval')
        : s.listen
          ? ui('Je t’écoute', 'Listening')
          : s.sources.size
            ? s.sources.values().next().value?.kind === 'answer'
              ? ui('Je te réponds', 'Replying')
              : ui('En cours', 'Working')
            : s.busy
              ? s.phase || ui('Je travaille', 'Working')
              : s.waiting
                ? ui('Prise en charge…', 'Sending to OpenCode…')
                : s.micOff
                  ? ui('Micro coupé', 'Mic off')
                  : s.voice
                    ? ui('Micro ouvert', 'Mic on')
                    : ui('Réponses écrites · micro ouvert', 'Text replies · mic on');
      info.textContent = s.micOff
        ? device.phone
          ? ui('Live ne t’entend plus. Rétablis le micro pour lui parler.', 'Live can’t hear you. Turn the mic on to talk to it.')
          : ui(
              'Live ne t’entend plus. Rétablis le micro pour lui parler, ou appuie sur M.',
              'Live can’t hear you. Turn the mic on to talk to it, or press M.',
            )
        : s.muted
        ? ui(
            'Le micro est coupé. Vérifie le casque ou les réglages système.',
            'Your mic is muted. Check your headset or system settings.',
          )
        : performance.now() < (s.alertUntil || 0)
          ? s.alert
          : s.noSignal
            ? ui(
                'Si tu parles, vérifie le micro et son niveau d’entrée.',
                'If you’re speaking, check your microphone and input level.',
              )
            : '';
    }
    function finishedSound(s) {
      if (!s.playing) return;
      s.playing = false;
      const seconds = (s.out.outputLatency || 0) + (s.out.baseLatency || 0);
      tell(s, 'played:' + Math.round(Math.min(0.6, Math.max(0, seconds)) * 1000));
    }
    // A soft tic-tac while the model thinks in silence: from the start of its reasoning to the first sign of the answer
    // (a word, a tool, the end of the turn). Never over speech (the output is suspended or playing then), never with
    // text replies only, and never longer than a minute.
    function tick(s, on) {
      clearInterval(s.ticker);
      s.ticker = null;
      if (!on || !s.voice || !s.out) return;
      let beat = 0;
      const until = Date.now() + 60000;
      const knock = () => {
        if (Date.now() > until) return tick(s, false);
        if (s.playing || !s.voice || s.out.state !== 'running') return;
        const t = s.out.currentTime + 0.01;
        const o = s.out.createOscillator();
        const g = s.out.createGain();
        o.type = 'sine';
        o.frequency.value = beat++ % 2 ? 1250 : 1750;
        g.gain.setValueAtTime(0.0001, t);
        g.gain.exponentialRampToValueAtTime(0.045, t + 0.004);
        g.gain.exponentialRampToValueAtTime(0.0001, t + 0.05);
        o.connect(g).connect(s.out.destination);
        o.start(t);
        o.stop(t + 0.06);
      };
      knock();
      s.ticker = setInterval(knock, 520);
    }

    function cut(s) {
      s.generation++;
      s.next = 0;
      s.decoding = Promise.resolve();
      for (const src of s.sources) {
        clearTimeout(src.startTimer);
        src.onended = null;
        try {
          src.stop();
        } catch {}
        src.disconnect();
      }
      if (s.sources.size) finishedSound(s);
      s.sources.clear();
    }
    // A correction belongs to one worker text block. Other blocks may already
    // be playing or decoding, including the answer to an earlier question.
    function withdraw(s, piece) {
      if (!piece) return;
      const suppressed = (s.suppressed ??= new Set());
      suppressed.add(piece);
      s.decoding.then(
        () => suppressed.delete(piece),
        () => suppressed.delete(piece),
      );
      for (const src of s.sources) {
        if (src.piece !== piece) continue;
        clearTimeout(src.startTimer);
        src.onended = null;
        try {
          src.stop();
        } catch {}
        src.disconnect();
        s.sources.delete(src);
      }
      s.next = 0;
      for (const src of s.sources) s.next = Math.max(s.next, src.until);
      if (!s.sources.size) finishedSound(s);
    }
    function playbackPosition(ctx) {
      const playhead = ctx.getOutputTimestamp?.().contextTime;
      if (Number.isFinite(playhead) && playhead > 0 && playhead <= ctx.currentTime) return playhead;
      return ctx.currentTime - (ctx.outputLatency || 0) - (ctx.baseLatency || 0);
    }
    function sound(s, array, meta) {
      const g = s.generation;
      s.decoding = s.decoding
        .then(async () => {
          if (active !== s || g !== s.generation || !s.voice || s.suppressed?.has(meta?.piece)) return;
          const b = await s.out.decodeAudioData(array);
          if (active !== s || g !== s.generation || !s.voice || s.suppressed?.has(meta?.piece)) return;
          const n = s.out.createBufferSource();
          n.buffer = b;
          n.connect(s.analyser);
          const start = Math.max(s.out.currentTime + 0.012, s.next);
          s.next = start + b.duration;
          n.until = s.next;
          n.piece = meta?.piece;
          s.sources.add(n);
          n.kind = meta?.tag;
          n.onended = () => {
            clearTimeout(n.startTimer);
            if (meta?.serial) tell(s, 'heard:' + meta.serial);
            n.disconnect();
            s.sources.delete(n);
            if (!s.sources.size) finishedSound(s);
            refresh(s);
          };
          try {
            n.start(start);
          } catch (error) {
            n.onended = null;
            s.sources.delete(n);
            n.disconnect();
            throw error;
          }
          // A buffered source may be scheduled behind several seconds of audio,
          // or the context can be suspended while listening. Only mark a real start.
          const began = () => {
            if (n.begun || g !== s.generation || active !== s || !s.sources.has(n)) return;
            clearTimeout(n.startTimer);
            if (playbackPosition(s.out) >= start) {
              n.begun = true;
              if (!s.playing) {
                s.playing = true;
                tell(s, 'playing');
              }
              // the first sound of the turn, an acknowledgement included: what the person waits for
              if (meta && ['answer', 'ack', 'echo'].includes(meta.tag) && s.timing?.id === meta.id && !s.timing.measured) {
                s.timing.measured = true;
                const delay = performance.now() - s.timing.t;
                $('#timing').textContent =
                  ui('Fin de parole → son ≈ ', 'End of speech → audio ≈ ') +
                  (delay / 1000).toFixed(2).replace('.', ui(',', '.')) +
                  ui(' s · synthèse ', ' s · synthesis ') +
                  meta.tts +
                  ' ms';
                // kept on the Spark with the turn's own measures, for the latency study (no words)
                tell(s, `timing:${meta.id}:${Math.min(999999, Math.round(delay))}:${Math.min(999999, Math.round(meta.tts || 0))}:${meta.tag}`);
              }
              if (meta?.serial && meta.tag === 'answer') tell(s, 'began:' + meta.serial);
            } else n.startTimer = setTimeout(began, Math.max(14, (start - s.out.currentTime) * 1000));
          };
          n.confirmStart = began;
          n.startTimer = setTimeout(began, Math.max(12, (start - s.out.currentTime) * 1000 + 3));

          refresh(s);
        })
        .catch(() => {
          if (active === s)
            row(
              'error',
              ui(
                'Lecture audio impossible. La réponse reste écrite.',
                'Can’t play audio. The reply stays in text.',
              ),
            );
        });
    }
    // A simultaneous spoken reply must not break an OpenCode text stream into pieces.
    function replyKey(m) {
      return (m.role || 'work') + '-' + m.id;
    }
    function renderLinks(el) {
      const txt = el.textContent;
      const pat = /https?:\/\/[^\s\x60<>"'«»]+/giu;
      let last = 0;
      const frag = document.createDocumentFragment();
      for (const match of txt.matchAll(pat)) {
        const value = match[0].replace(/[.,!?:;)\]}]+$/u, '');
        let u;
        try {
          u = new URL(value);
        } catch {
          continue;
        }
        if (!['http:', 'https:'].includes(u.protocol) || u.username || u.password || value.length > 2048)
          continue;
        const a = document.createElement('a');
        a.href = u.href;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        a.referrerPolicy = 'no-referrer';
        a.textContent = value;
        frag.append(txt.slice(last, match.index), a);
        last = match.index + value.length;
      }
      if (last) {
        frag.append(txt.slice(last));
        el.replaceChildren(frag);
      }
    }
    function closeReply(s, m) {
      const key = replyKey(m),
        el = s.replies?.get(key);
      if (!el) return;
      const txt = el.textContent;
      if (s.replies.size > 140) s.replies.delete(s.replies.keys().next().value);
      // Style inline code and emphasis only. Do not interpret links or markup as HTML.
      if (txt.includes('**') || txt.includes(String.fromCharCode(96))) {
        const rich = document.createDocumentFragment();
        let last = 0;
        for (const m of txt.matchAll(
          /(?<!\x60)\x60([^\x60\n]{1,220})\x60(?!\x60)|(?<!\*)\*\*([^*\n]{1,140})\*\*(?!\*)/g,
        )) {
          const plain = node('span', txt.slice(last, m.index));
          renderLinks(plain);
          rich.append(plain, node(m[1] ? 'code' : 'strong', m[1] || m[2]));
          last = m.index + m[0].length;
        }
        if (last) {
          const tail = node('span', txt.slice(last));
          renderLinks(tail);
          rich.append(tail);
          el.replaceChildren(rich);
          return;
        }
      }
      renderLinks(el);
    }
    function event(s, m) {
      // A device can disappear while a permission is pending. Reuse the
      // authenticated channel, without requesting either input or output audio.
      if (s.reviewOnly) {
        if (m.k === 'sync') {
          setPermissions(s, m.permissions);
          return;
        }
        if (m.k === 'ready') {
          s.ready = true;
          go.lastElementChild.textContent = ui('Retour', 'Back');
          state.textContent = ui('OpenCode attend ton accord', 'OpenCode needs your approval');
          info.textContent = '';
          if (!s.pending.size) end(s);
          return;
        }
        if (!['ended', 'permission', 'permission_end'].includes(m.k)) return;
      }
      switch (m.k) {
        case 'sync':
          // Restore only the visible conversation, never microphone frames, audio or actions.
          events.replaceChildren();
          if (m.earlier)
            row(
              'note',
              ui(
                'Extrait récent. Consulte l’historique pour les échanges précédents.',
                'Recent messages only. See History for earlier exchanges.',
              ),
            );
          for (const row of m.events || []) event(s, row);
          if (reviewTurn === s.session) {
            row('note', lostRequest());
            reviewTurn = null;
          }
          s.listen = false;
          s.waiting = false;
          s.timing = null;
          s.phase = '';
          s.busy = !!m.busy;
          s.worker = !!m.worker;
          s.voice = !!m.voice;
          setPermissions(s, m.permissions);
          if (!m.storage)
            row('error', ui('L’historique est incomplet sur le disque.', 'History on disk is incomplete.'));
          break;
        case 'permission':
          s.pending.set(m.id, m.text);
          showPermission(s);
          break;
        case 'storage_error':
          row('error', ui('L’historique est incomplet sur le disque.', 'History on disk is incomplete.'));
          break;
        case 'permission_end':
          s.decided.delete(m.id);
          s.pending.delete(m.id);
          showPermission(s);
          row(
            'note',
            m.state === 'once'
              ? ui('Autorisé une fois', 'Allowed once')
              : m.state === 'reject'
                ? ui('Autorisation refusée', 'Permission denied')
                : m.state === 'oversized'
                  ? ui(
                      'Action refusée. La demande est trop longue pour être affichée en entier. Demande à OpenCode de la fractionner.',
                      'Action denied. The request is too large to display in full. Ask OpenCode to split it.',
                    )
                  : ui('Demande terminée', 'Request closed'),
          );
          if (s.reviewOnly && s.ready && !s.pending.size) {
            end(s);
            return;
          }
          break;
        case 'ended':
          if (m.text) row('note', m.text);
          s.closing = true;
          end(s);
          return;
        case 'worker':
          s.worker = m.running;
          break;
        case 'ready':
          if (!s.ready) checkDevices(s);
          s.ready = true;
          surface.classList.remove('working');
          go.disabled = false;
          go.classList.add('live');
          go.lastElementChild.textContent = ui('Terminer', 'End');
          // the Spark forgets the switch at each attach: say it again, as this page holds it
          tell(s, s.micOff ? 'mic:off' : 'mic:on');
          showMic(s);
          $('#sig').classList.add('on');
          statusLine.textContent = s.settings;
          draft.textContent = '';
          break;
        case 'speech':
          s.listen = true;
          s.out
            .suspend()
            .then(() => {
              for (const n of s.sources) n.confirmStart?.();
            })
            .catch(() => {});
          draft.textContent = '…';
          break;
        case 'partial':
          draft.textContent = '';
          draftBubble(s, m.text || '…');
          break;
        case 'ignored':
          if (m.listening) break;
          s.listen = false;
          draft.textContent = '';
          dropDraft(s);
          if (!s.choosing && !s.closing) s.out.resume().catch(() => {});
          break;
        case 'cut':
          cut(s);
          break;
        case 'withdraw':
          withdraw(s, m.piece);
          break;
        case 'user':
          tick(s, false);
          s.waiting = true;
          if (!m.listening) {
            s.listen = false;
            if (!s.choosing && !s.closing) s.out.resume().catch(() => {});
            draft.textContent = '';
          }
          s.orders ??= new Map();
          {
            // the final recognition takes the place of the draft written while the person spoke; a sentence that
            // completes an unfinished one takes that one's bubble
            let turn = null;
            const before = m.replaces != null ? s.orders.get(m.replaces) : null;
            if (before?.isConnected) {
              dropDraft(s);
              s.orders.delete(m.replaces);
              turn = before;
              delete turn.dataset.delivery;
              turn.removeAttribute('aria-label'); // a screen reader read the fragment and its receipt
              turn.textContent = m.text;
            } else if (s.draftRow?.isConnected) {
              turn = s.draftRow;
              s.draftRow = null;
              turn.className = 'msg you';
              turn.removeAttribute('aria-hidden');
              turn.textContent = m.text;
            }
            s.orders.set(m.id, turn || row('msg you', m.text));
          }
          if (s.orders.size > 140) s.orders.delete(s.orders.keys().next().value);
          $('#timing').textContent = '';
          s.timing = {
            id: m.id,
            t: performance.now() - (m.stats?.silence || 0) - (m.stats?.final || 0) - (m.stats?.extra || 0),
          };
          break;
        case 'receipt': {
          tick(s, false);
          s.waiting = false;
          const turn = s.orders?.get(m.id);
          if (turn) {
            const follow = nearEnd();
            turn.dataset.delivery = m.text;
            turn.toggleAttribute('data-unconfirmed', m.unconfirmed === true);
            turn.setAttribute('aria-label', turn.textContent + ' · ' + m.text);
            if (follow) events.scrollTop = events.scrollHeight;
          }
          break;
        }
        case 'phase':
          s.phase = ui('Je réfléchis', 'Thinking');
          tick(s, true);
          break;
        case 'busy':
          if (!s.busy) s.phase = '';
          s.busy = true;
          break;
        case 'boundary':
          tick(s, false);
          closeReply(s, m);
          break;
        case 'note':
          row('note', m.text);
          break;
        case 'correction':
          {
            const el = s.replies?.get(replyKey(m));
            if (el) el.textContent = m.text;
          }
          break;
        case 'tool':
          tick(s, false);
          s.phase =
            {
              write: ui('Je prépare le fichier', 'Preparing the file'),
              edit: ui('Je prépare la modification', 'Preparing the edit'),
              read: ui('Je prépare la lecture', 'Getting ready to read'),
              shell: ui('Je prépare une commande', 'Preparing a command'),
              webfetch: ui('Je consulte la page', 'Checking the page'),
              websearch_web_search: ui('Je cherche sur le web', 'Searching the web'),
            }[m.name] || ui('Je travaille', 'Working');
          s.lastTool = row(
            'tool',
            {
              shell: 'Terminal',
              skill: ui('Chargement d’une compétence', 'Loading a skill'),
              subagent: ui('Sous-agent OpenCode', 'OpenCode subagent'),
              execute: ui('Exécution', 'Running'),
              webfetch: ui('Lecture d’une page', 'Reading a page'),
              websearch_web_search: ui('Recherche sur le web', 'Web search'),
              question: 'Question',
              read: ui('Lecture du fichier', 'Reading the file'),
              write: ui('Écriture du fichier', 'Writing the file'),
              edit: ui('Modification du fichier', 'Editing the file'),
              glob: ui('Recherche de fichiers', 'Finding files'),
              grep: ui('Recherche dans les fichiers', 'Searching in files'),
              parole_mode: ui('Réglage de la voix', 'Voice settings'),
              parole_retrouver: ui('Mémoire de la conversation', 'Conversation memory'),
            }[m.name] || ui('Action en cours', 'Action in progress'),
          );
          if (m.ref) {
            s.toolRefs ??= new Map();
            s.toolRefs.set(m.ref, s.lastTool);
          }
          break;
        case 'file':
          tick(s, false);
          s.phase = m.label;
          {
            const node = s.toolRefs?.get(m.ref) || row('tool', m.label);
            node.textContent = m.label + ' …';
            s.toolRefs ??= new Map();
            s.toolRefs.set(m.ref, node);
          }
          break;
        case 'result': {
          tick(s, false);
          s.phase = ui('Je vérifie la suite', 'Checking what’s next');
          const t = s.toolRefs?.get(m.ref);
          if (t)
            t.textContent =
              t.textContent.replace(/ …$/, '') +
              (m.ok ? ui(' · fait', ' · done') : ui(' · échec', ' · failed') + (m.code ? ' ' + m.code : ''));
          if (t) t.classList.add(m.ok ? 'done' : 'failed');
          s.toolRefs?.delete(m.ref);
          break;
        }
        case 'part': {
          tick(s, false);
          s.replies ??= new Map();
          const key = replyKey(m);
          let el = s.replies.get(key);
          if (!el || !el.isConnected) {
            el = row('msg her', '');
            el.dataset.author = m.role || 'work';
            // one assistant on screen as in speech: which part answered is no label (how it works is said when asked)
            el.setAttribute('aria-label', 'Alzeo Live');
            s.replies.set(key, el);
          }
          const follow = nearEnd();
          el.textContent += m.text;
          if (follow) events.scrollTop = events.scrollHeight;
          if (m.role === 'voice') {
            s.voiceRow = { id: m.id, el };
            closeReply(s, m);
          }
          break;
        }
        case 'updated':
          if (s.voiceRow?.id === m.id && s.voiceRow.el.isConnected) s.voiceRow.el.textContent = m.text;
          break;
        case 'mode':
          s.voice = m.voice;
          if (!s.voice) cut(s);
          row(
            'note',
            s.voice
              ? ui('Voix réactivée', 'Voice back on')
              : ui('Réponses écrites · micro ouvert', 'Text replies · mic on'),
          );
          break;
        case 'done':
          tick(s, false);
          s.busy = m.busy;
          if (!m.busy) {
            s.phase = '';
            s.waiting = false;
          }
          closeReply(s, m);
          break;
        case 'sound':
          s.meta = m;
          break;
        case 'error':
          row('error', m.text);
          break;
      }
      refresh(s);
    }

    function setPermissions(s, items) {
      s.pending.clear();
      for (const item of items || []) s.pending.set(item.id, item.text);
      showPermission(s);
    }
    function showPermission(s) {
      const area = $('#approval');
      area.replaceChildren();
      area.hidden = !s.pending.size;
      if (area.hidden) return;
      const [id, text] = s.pending.entries().next().value;
      const choice = (value) => {
        if (active !== s || s.closing || s.decided.has(id) || !s.pending.has(id)) return;
        if (tell(s, 'permit:' + id + ':' + value)) {
          s.decided.add(id);
          for (const b of area.querySelectorAll('button')) b.disabled = true;
        }
      };
      const buttons = node('div', '', 'buttons');
      buttons.append(
        button(ui('Refuser', 'Deny'), () => choice('reject'), 'danger'),
        button(ui('Autoriser une fois', 'Allow once'), () => choice('once'), 'small'),
      );
      if (s.decided.has(id)) for (const b of buttons.children) b.disabled = true;
      area.append(
        node('strong', ui('OpenCode demande ton accord', 'OpenCode needs your approval')),
        node('pre', text),
        buttons,
      );
    }
    const finish = $('#finish');
    let finishing = null,
      ending = null;
    function resumeLive() {
      const s = active;
      if (s?.closing) return;
      finish.close();
      finishing = null;
      controls();
      if (!s) return;
      s.choosing = false;
      s.mic?.getAudioTracks().forEach((t) => {
        t.enabled = !s.micOff;
      });
      if (!s.listen) s.out.resume().catch(() => {});
      controls();
      refresh(s);
    }
    function askEnd(s, sid) {
      if (finish.open || s?.closing) return;
      finishing = sid;
      if (s) {
        s.choosing = true;
        s.mic?.getAudioTracks().forEach((t) => {
          t.enabled = false;
        });
        s.out.suspend().catch(() => {});
      }
      $('#finish-title').textContent = ui('Terminer Alzeo Live ?', 'End Alzeo Live?');
      $('#finish-desc').textContent = !s
        ? ui(
            'Le micro est coupé. Que faire du travail en cours ? Les actions déjà effectuées restent en place.',
            'The mic is off. What should happen to work in progress? Completed actions stay in place.',
          )
        : ui(
            'Le micro est en pause. Que faire du travail en cours ? Les actions déjà effectuées restent en place.',
            'The mic is paused. What should happen to work in progress? Completed actions stay in place.',
          );
      $('#keep').textContent = ui('Laisser OpenCode finir', 'Let OpenCode finish');
      $('#halt').textContent = ui('Arrêter aussi le travail', 'Also stop the work');
      $('#back').textContent = ui('Revenir', 'Go back');
      $('#keep').disabled = $('#halt').disabled = false;
      finish.showModal();
      controls();
    }
    async function requestEnd(s, sid, action = 'end') {
      if (!sid || s?.closing || ending) return;
      if (action === 'end' && s && (s.busy || s.worker || s.listen || s.waiting || s.pending.size)) {
        askEnd(s, sid);
        return;
      }
      if (s) {
        s.closing = true;
        go.disabled = true;
        s.mic?.getAudioTracks().forEach((t) => {
          t.enabled = false;
        });
        s.out.suspend().catch(() => {});
      }
      ending = sid;
      controls();
      $('#keep').disabled = $('#halt').disabled = $('#back').disabled = true;
      try {
        await request(action, { session: sid });
        if (run?.session === sid) {
          run.stage = 'ending';
          run.active = true;
        }
        if (s && s === active) end(s);
        finish.close();
        finishing = null;
        if (!visible) return;
        if (action === 'leave')
          info.textContent = ui(
            'Micro coupé. OpenCode termine le travail.',
            'Mic off. OpenCode is finishing the task.',
          );
        refreshSoon();
      } catch (e) {
        if (!visible || (s && active !== s)) return;
        if (s) s.closing = false;
        if (e.message === 'working') askEnd(s, sid);
        else {
          resumeLive();
          problem(e);
        }
      } finally {
        ending = null;
        $('#keep').disabled = $('#halt').disabled = $('#back').disabled = false;
        controls();
      }
    }
    finish.addEventListener('cancel', (e) => {
      e.preventDefault();
      if (!ending) resumeLive();
    });
    $('#back').onclick = resumeLive;
    $('#keep').onclick = () => requestEnd(active, finishing, 'leave');
    $('#halt').onclick = () => requestEnd(active, finishing, 'interrupt');
    $('#end-detached').onclick = () => requestEnd(null, run?.session);
    // A session this browser does not own (its tab lost, another device) can be ended here, after a second press: it
    // stops at once for the other browser too, OpenCode with it
    let endOtherUntil = 0,
      endOtherSince = null; // the session the first press was about: a poll may bring a new one within the 10 s
    // said until the second press or its 10 s, status redraws included
    const endOtherAsk = () =>
      ui(
        'Elle s’arrête tout de suite pour l’autre onglet ou appareil, et OpenCode aussi. Appuie encore pour confirmer.',
        'It stops at once for the other tab or device, and OpenCode too. Press again to confirm.',
      );
    $('#end-other').onclick = async () => {
      const b = $('#end-other');
      if (performance.now() > endOtherUntil) {
        endOtherUntil = performance.now() + 10000;
        endOtherSince = run?.started ?? null;
        b.textContent = ui('Oui, terminer l’autre session', 'Yes, end the other session');
        info.textContent = endOtherAsk();
        setTimeout(() => {
          if (performance.now() >= endOtherUntil) b.textContent = ui('Terminer cette session', 'End that session');
        }, 10100);
        return;
      }
      endOtherUntil = 0;
      b.disabled = true;
      try {
        // the session this page showed, and no other that started meanwhile
        await request('end_other', { started: endOtherSince });
        info.textContent = ui('Session terminée. Tu peux démarrer.', 'Session ended. You can start.');
      } catch (e) {
        if (e?.message === 'working')
          info.textContent = ui(
            'L’autre session prépare Live en ce moment. Réessaie dans un instant.',
            'The other session is setting Live up right now. Try again in a moment.',
          );
        else if (e?.message === 'changed')
          info.textContent = ui(
            'Cette session a changé entre-temps : rien n’a été arrêté.',
            'That session changed meanwhile: nothing was stopped.',
          );
        else problem(e);
      } finally {
        b.disabled = false;
        b.textContent = ui('Terminer cette session', 'End that session');
        refreshSoon(300);
      }
    };
    function inUse(p) {
      const at = p.since
        ? new Date(p.since * 1000).toLocaleTimeString(currentLang() === 'fr' ? 'fr-FR' : 'en-GB', {
            hour: '2-digit',
            minute: '2-digit',
          })
        : '';
      // under the title that says Live is in use: where, since when, and what happens to a tab that is gone
      let text = at
        ? ui(`Dans un autre onglet ou sur un autre appareil, depuis ${at}.`, `In another tab or on another device, since ${at}.`)
        : ui('Dans un autre onglet ou sur un autre appareil.', 'In another tab or on another device.');
      if (p.away)
        text +=
          ' ' +
          (p.busy
            ? ui(
                'L’autre onglet ou appareil ne répond plus : Live l’attend jusqu’à 3 minutes après la fin du travail d’OpenCode, puis s’arrête tout seul.',
                'The other tab or device no longer answers: Live waits for it up to 3 minutes after OpenCode finishes, then stops by itself.',
              )
            : ui(
                'L’autre onglet ou appareil ne répond plus : Live l’attend jusqu’à 3 minutes, puis s’arrête tout seul.',
                'The other tab or device no longer answers: Live waits for it up to 3 minutes, then stops by itself.',
              ));
      return text;
    }
    $('#review-detached').onclick = () => {
      if (canResume() && run.room.permission && !ending) startMic(run.session, true, true);
    };
    const lostRequest = () =>
      ui(
        'Vérifie le dernier message avant de répéter ta demande.',
        'Check the last message before repeating your request.',
      );
    function end(s, why = '') {
      if (active !== s) return;
      tick(s, false);
      finish.close();
      active = null;
      showMic(null);
      $('#mic-said').textContent = '';
      s.ready = false;
      cut(s);
      clearTimeout(s.healthTimer);
      finishing = null;
      if (s.closing && run?.session === s.session) {
        run.stage = 'ending';
        run.active = true;
      }
      if (visible && s.socket && !s.closing && run?.session === s.session) {
        // Only remember which conversation to check. Never resend a partial
        // phrase, a microphone buffer or a command on reconnect.
        if (why && !s.reviewOnly && (s.listen || s.waiting)) {
          reviewTurn = s.session;
          why += ' ' + lostRequest();
        }
        releasing = { session: s.session, until: performance.now() + 7000, why };
      }
      // Closing a tab or losing the microphone must leave the session resumable.
      // Only an explicit End operation above can finish a conversation.
      s.socket?.close();
      s.mic?.getTracks().forEach((t) => t.stop());
      s.node?.disconnect();
      if (s.node) s.node.port.onmessage = null;
      s.input?.close().catch(() => {});
      s.out?.close().catch(() => {});
      $('#approval').hidden = true;
      $('#approval').replaceChildren();
      go.classList.remove('live');
      go.lastElementChild.textContent =
        releasing || canResume() ? ui('Reprendre', 'Resume') : ui('Démarrer', 'Start');
      $('#sig').classList.remove('on');
      micPower = 0;
      state.textContent = '';
      info.textContent = why;
      statusLine.textContent = ui('Micro coupé', 'Microphone off');
      $('#mode').textContent = $('#timing').textContent = '';
      draft.textContent = '';
      controls();
      refreshSoon();
    }

    async function startMic(session, resuming = false, reviewOnly = false) {
      if (active || !visible || probe || prefs.open || !session) return;
      clearNotice();
      $('#end-detached').hidden = true;
      $('#review-detached').hidden = true;
      releasing = null;
      clearTimeout(pollTimer);
      const s = (active = {
        session,
        resuming,
        reviewOnly,
        // a person who muted, then lost the link, is not heard again by surprise when it comes back
        micOff: mutedSession === session,
        pending: new Map(),
        decided: new Set(),
        listen: false,
        busy: false,
        voice: true,
        ready: false,
        sources: new Set(),
        generation: 0,
        next: 0,
        decoding: Promise.resolve(),
      });
      controls();
      go.classList.add('live');
      go.lastElementChild.textContent = ui('Annuler', 'Cancel');
      state.textContent = ui('Connexion…', 'Connecting…');
      info.textContent = ui(
        'Autorise le micro si ton navigateur le demande.',
        'Allow microphone access if your browser asks.',
      );
      let step = 'audio';
      try {
        if (reviewOnly) {
          attachSocket(s, session);
          return;
        }
        if (!usable()) throw Error('context');
        s.out = new AudioContext({ latencyHint: 'interactive' });
        s.input = new AudioContext({ sampleRate: 16000, latencyHint: 'interactive' });
        // Auto-attach runs without a user gesture: resume() may never settle.
        const resumed = await Promise.race([
          Promise.all([s.out.resume(), s.input.resume()]).then(() => true),
          new Promise((r) => setTimeout(r, 2500, false)),
        ]);
        if (active !== s) return;
        if (!resumed) {
          end(
            s,
            ui(
              'Touche Reprendre pour activer le son et le micro.',
              'Press Resume to turn on sound and the mic.',
            ),
          );
          return;
        }
        s.analyser = s.out.createAnalyser();
        s.analyser.fftSize = 1024;
        s.samples = new Float32Array(1024);
        s.analyser.connect(s.out.destination);
        await s.input.audioWorklet.addModule('/static/live/mic.js');
        if (active !== s) return;
        const options = audioOptions();
        step = 'mic';
        s.mic = await navigator.mediaDevices.getUserMedia(options);
        step = 'audio';
        if (active !== s) {
          s.mic.getTracks().forEach((t) => t.stop());
          return;
        }
        microphones();
        const track = s.mic.getAudioTracks()[0],
          setting = track.getSettings();
        track.enabled = !s.micOff;
        track.onended = () =>
          end(
            s,
            ui(
              'Le micro a été déconnecté. Vérifie-le puis touche Reprendre.',
              'The mic was disconnected. Check it, then press Resume.',
            ),
          );
        // A hardware switch or the OS can mute the track without ending it.
        s.muted = track.muted;
        track.onmute = () => {
          s.muted = true;
          refresh(s);
        };
        track.onunmute = () => {
          s.muted = false;
          refresh(s);
        };
        s.settings =
          ui('Micro actif · ', 'Mic on · ') +
          (setting.echoCancellation === true
            ? ui('Anti-écho actif', 'Echo cancellation on')
            : setting.echoCancellation === false
              ? ui('Anti-écho désactivé', 'Echo cancellation off')
              : ui('Écho non vérifié', 'Echo not checked')) +
          (setting.noiseSuppression ? ui(' · Bruit réduit', ' · Noise reduced') : '');
        const src = s.input.createMediaStreamSource(s.mic);
        s.node = new AudioWorkletNode(s.input, 'voice-input', { numberOfInputs: 1, numberOfOutputs: 0 });
        if (s.input.sampleRate !== 16000) throw Error('sample rate');
        s.node.port.onmessage = (e) => {
          if (!s.ready || active !== s || s.choosing || s.closing) return;
          const a = new Int16Array(e.data);
          let en = 0;
          for (let v of a) en += v * v;
          micPower = s.micOff ? 0 : Math.min(1, Math.sqrt(en / a.length) / 3500);
          // A live track can send exact zeros without firing a mute event.
          // Diagnose initial digital silence only, never a normal pause, nor the person's own switch.
          if (!s.hadSignal && !s.micOff) {
            s.hadSignal = en > 0;
            s.initialSamples = (s.initialSamples || 0) + a.length;
            const silent = !s.hadSignal && s.initialSamples >= 12 * s.input.sampleRate;
            if (silent !== !!s.noSignal) {
              s.noSignal = silent;
              refresh(s);
            }
          }
          if (s.socket.bufferedAmount > 96000) {
            end(
              s,
              ui(
                'Le réseau ralentit. Appuie sur Reprendre pour continuer.',
                'The network is slow. Press Resume to continue.',
              ),
            );
            return;
          }
          tell(s, s.micOff ? new ArrayBuffer(e.data.byteLength) : e.data);
        };
        src.connect(s.node);
        attachSocket(s, session);
      } catch (e) {
        end(
          s,
          step === 'mic' || e?.message === 'context'
            ? micReason(e)
            : ui(
                'Impossible de préparer l’audio. Recharge la page ou essaie un autre navigateur.',
                'Couldn’t set up audio. Reload the page or try another browser.',
              ),
        );
      }
    }

    function attachSocket(s, session) {
      // The transcript stays until 'sync' replaces it, so a refused resume keeps it.
      const url = new URL('/api/live/stream', location.href);
      url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
      const sock = (s.socket = new WebSocket(url, 'alzeo-live.' + session));
      sock.binaryType = 'arraybuffer';
      info.textContent = s.reviewOnly ? '' : ui('Préparation de la voix…', 'Preparing voice…');
      setTimeout(() => {
        if (active === s && !s.ready)
          end(
            s,
            ui(
              'Le Spark ne répond pas. Vérifie la connexion puis touche Reprendre.',
              'The Spark isn’t responding. Check the connection, then press Resume.',
            ),
          );
      }, 15000);
      sock.onmessage = (e) => {
        if (active !== s) return;
        if (typeof e.data === 'string') {
          const m = JSON.parse(e.data);
          event(s, m);
        } else {
          const meta = s.meta;
          s.meta = null;
          if (meta && !s.reviewOnly) sound(s, e.data, meta);
        }
      };
      // Expected after an explicit End. Before 'ready' it means the server refused this attach.
      sock.onclose = () =>
        end(
          s,
          s.closing
            ? ''
            : !s.ready
              ? ui(
                  'Reprise impossible pour l’instant : la session a changé ou se libère encore.',
                  'Can’t resume yet: the session changed or is still being released.',
                )
              : ui(
                  'Connexion perdue. Vérifie ta connexion puis touche Reprendre.',
                  'Connection lost. Check your connection, then press Resume.',
                ),
        );
    }
    function labels() {
      const setTitle = (id, text) => {
        $(id).title = text;
        $(id).setAttribute('aria-label', text);
      };
      setTitle('#history', ui('Historique local', 'Local history'));
      setTitle('#preview', ui('Écouter cette voix', 'Preview this voice'));
      $('#project-label').textContent = ui('Projet sur ce Spark', 'Project on this Spark');
      $('#project-help').textContent = ui(
        'Laisse vide pour utiliser ton dossier Alzeo Live. Pour un projet existant, indique son chemin dans ton dossier personnel. Les permissions OpenCode s’appliquent.',
        'Leave blank to use your Alzeo Live folder. To work on an existing project, enter a folder under your home directory. OpenCode permissions apply.',
      );
      $('#save-settings').textContent = ui('Terminé', 'Done');
      $('#archive-title').textContent = ui('Historique local', 'Local history');
      $('#history-note').textContent = ui(
        'Ce Spark conserve le texte des conversations. Aucun enregistrement du micro.',
        'This Spark keeps the conversation text. Microphone audio is never saved.',
      );
      $('#archive-close').textContent = ui('Fermer', 'Close');
      $('#review-close').textContent = ui('Annuler', 'Cancel');
      $('#end-detached').textContent = ui('Terminer la session', 'End session');
      $('#end-other').textContent = ui('Terminer cette session', 'End that session');
      $('#review-detached').textContent = ui(
        'Examiner la demande sans micro',
        'Review request without a mic',
      );
      if (settings) guide();
    }
    function stopPreview() {
      if (sample) {
        sample.pause();
        sample = null;
      }
      $('#preview').classList.remove('playing');
      $('#preview').setAttribute('aria-pressed', 'false');
      $('#preview-help').textContent = '';
    }
    $('#preview').onclick = async () => {
      if (sample) {
        stopPreview();
        return;
      }
      stopCheck();
      if (!profiles[currentLang()].voices.includes(speaker.value)) return;
      const p = (sample = new Audio('/static/live/samples/' + speaker.value + '.mp3'));
      $('#preview').classList.add('playing');
      $('#preview').setAttribute('aria-pressed', 'true');
      p.onended = () => {
        if (p === sample) stopPreview();
      };
      try {
        await p.play();
      } catch {
        if (p === sample) {
          stopPreview();
          $('#preview-help').textContent = ui('Vérifie la sortie audio.', 'Check your audio output.');
        }
      }
    };
    // The guide of a browser that may not use its microphone here: plain http on an address other than localhost.
    // The box says what it offers (settings.reach, from live_reach.py) and the page knows the device it runs on: the
    // simplest way comes first, open, with its command or its link ready, and the others fold under it. A phone gets
    // only what a phone can do: neither a terminal for SSH nor NVIDIA Sync, which runs on Windows, macOS and Ubuntu.
    const device = (() => {
      const ua = navigator.userAgent || '';
      const ios = /iPhone|iPad|iPod/.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
      return { phone: ios || /Android/.test(ua) };
    })();
    const sshDraft = {};
    let reachTimer = 0;
    // while a step the person takes on the box is pending (a Serve rule, Tailscale to start), the box is asked again
    // every few seconds, and the guide redrawn when its answer changed: the link shows up without a reload
    function watchReach(on) {
      clearTimeout(reachTimer);
      if (!on) return;
      reachTimer = setTimeout(async () => {
        if (!visible || window.isSecureContext || !settings) return;
        try {
          const next = await request('reach');
          if (visible && JSON.stringify(next) !== JSON.stringify(settings.reach)) {
            settings.reach = next;
            return guide();
          }
        } catch {}
        watchReach(true);
      }, 4000);
    }
    // a command box as tall as its text at the width it gets (three rows clipped the SSH command on a phone)
    function fitCommands() {
      for (const t of $('#ssh').querySelectorAll('textarea')) {
        t.style.height = 'auto';
        t.style.height = t.scrollHeight + 2 + 'px';
      }
    }
    function commandBox(text, label) {
      const box = node('textarea'),
        note = node('span', '', 'soft'),
        row = node('div', '', 'buttons'),
        wrap = node('div', '', 'command');
      box.readOnly = true;
      box.spellcheck = false;
      box.rows = 1;
      box.value = shellLines(text);
      box.setAttribute('aria-label', label);
      note.setAttribute('role', 'status');
      const copy = button(
        ui('Copier', 'Copy'),
        async () => {
          let ok = false;
          if (navigator.clipboard?.writeText)
            try {
              await navigator.clipboard.writeText(box.value);
              ok = true;
            } catch {}
          if (!ok) {
            // the clipboard API needs a secure context, which this page is not; iOS selects a read-only box only
            // while it is editable, for the instant of the copy
            box.readOnly = false;
            box.focus();
            box.setSelectionRange(0, box.value.length);
            try {
              ok = document.execCommand('copy');
            } catch {}
            box.readOnly = true;
          }
          note.textContent = ok
            ? ui('Commande copiée', 'Command copied')
            : device.phone
              ? ui('Appui long sur la commande pour la copier.', 'Long-press the command to copy it.')
              : ui('Appuie sur ⌘C ou Ctrl+C.', 'Press ⌘C or Ctrl+C.');
        },
        'small',
      );
      copy.setAttribute('aria-label', ui('Copier : ', 'Copy: ') + label);
      row.append(note, copy);
      wrap.append(box, row);
      return wrap;
    }
    function opener(text, href) {
      const a = node('a', text, 'cta');
      a.href = href;
      return a;
    }
    // The other address the guide opens (HTTPS, or localhost) asks to sign in again: cookies are per host. A code the
    // page draws, valid once and 10 minutes, rides in the link, or is shown to type: nobody goes to a terminal for one.
    const drawCode = async () => (await request('signin_code')).code;
    function withCode(a) {
      a.onclick = async (ev) => {
        ev.preventDefault();
        let code = '';
        try {
          code = await drawCode();
        } catch {}
        location.href = code ? a.href + '&code=' + code : a.href;
      };
      return a;
    }
    function codeArea() {
      const wrap = node('div', '', 'signin'),
        out = node('p', '', 'address');
      out.setAttribute('role', 'status');
      const b = button(
        ui('Afficher un code de connexion', 'Show a sign-in code'),
        async () => {
          b.disabled = true;
          try {
            const code = await drawCode();
            out.textContent = ui(
              `Code de connexion : ${code.slice(0, 4)} ${code.slice(4)}, valable une fois pendant 10 minutes.`,
              `Sign-in code: ${code.slice(0, 4)} ${code.slice(4)}, valid once for 10 minutes.`,
            );
          } catch {
            out.textContent = ui('Pas de code pour l’instant, réessaie.', 'No code right now, try again.');
          } finally {
            b.disabled = false;
          }
        },
        'small',
      );
      wrap.append(
        node(
          'p',
          ui(
            'Là-bas, le cockpit te demandera de te connecter : tape ce code, sans aller chercher la clé.',
            'There, the cockpit asks you to sign in: type this code, no need to fetch the key.',
          ),
          'soft',
        ),
        b,
        out,
      );
      return wrap;
    }
    function waiting(text) {
      const p = node('p', text, 'wait');
      p.setAttribute('role', 'status');
      return p;
    }
    function onBoxWay(r) {
      const href = 'http://localhost:' + settings.port + '/#live';
      const body = [
        node(
          'p',
          ui(
            'Tu es sur le Spark lui-même : par localhost, ton navigateur autorise le micro.',
            'You are on the Spark itself: over localhost, your browser allows the microphone.',
          ),
        ),
        withCode(opener(ui('Ouvrir Live sur ce Spark', 'Open Live on this Spark'), href)),
        node('p', href, 'address'),
      ];
      if (r.box_mic === false)
        body.push(
          node(
            'p',
            ui(
              'Le Spark n’a pas de micro intégré : branche un casque, un micro ou une webcam USB avant de commencer.',
              'The Spark has no built-in microphone: plug in a USB headset, microphone or webcam before you start.',
            ),
            'soft',
          ),
        );
      return { title: ui('Sur ce Spark', 'On this Spark'), body };
    }
    // A Tailscale command as a person retypes it: one option per line, so that a phone never wraps it inside an
    // option (it broke `--https` in two), each line ending in a continuation the shell reads as one command
    function shellLines(cmd) {
      return cmd
        .split(' && ')
        .map((rule) => {
          const m = /^(sudo tailscale serve --bg) (--https=\d+) (\S+)$/.exec(rule);
          return m ? `${m[1]} \\\n  ${m[2]} \\\n  ${m[3]}` : rule;
        })
        .join(' &&\n');
    }
    function tailscaleWay(r, onBox = false) {
      const ts = r.tailscale || {},
        here = r.here || {},
        // the tailnet the other device must be in, by its name (a company tailnet, a shared or tagged Spark: no account
        // is the same, the tailnet is)
        net = ts.name ? ts.name.split('.').slice(1).join('.') : '',
        // on the Spark's own screen this way is for the other devices; elsewhere, for the device the page runs on
        title = onBox ? ui('Depuis un autre appareil, avec Tailscale', 'From another device, with Tailscale') : ui('Avec Tailscale', 'With Tailscale'),
        notes = [];
      if (device.phone)
        notes.push(
          node(
            'p',
            ui(
              'Cet appareil n’a pas de terminal : lance la commande sur le Spark, ou sur un ordinateur relié au Spark en SSH.',
              'This device has no terminal: run the command on the Spark, or on a computer connected to it over SSH.',
            ),
            'soft',
          ),
        );
      if (!onBox && !here.tailnet)
        notes.push(
          node(
            'p',
            ui(
              net
                ? `Cet appareil a aussi besoin de l’app Tailscale, dans le même tailnet que le Spark (${net}).`
                : 'Cet appareil a aussi besoin de l’app Tailscale, dans le même tailnet que le Spark.',
              net
                ? `This device needs the Tailscale app too, in the same tailnet as the Spark (${net}).`
                : 'This device needs the Tailscale app too, in the same tailnet as the Spark.',
            ),
            'soft',
          ),
        );
      if (ts.installed === null || ts.running === null)
        return {
          title,
          wait: true,
          body: [
            node(
              'p',
              ui(
                'Je n’arrive pas à lire l’état de Tailscale sur le Spark pour l’instant. La page réessaie toute seule.',
                'I cannot read the state of Tailscale on the Spark right now. This page tries again by itself.',
              ),
            ),
            waiting(ui('Nouvel essai dans quelques secondes…', 'Trying again in a few seconds…')),
          ],
        };
      if (!ts.installed) {
        const how = node('p', '', 'links');
        // the Spark needs the Linux client, the other device the app; NVIDIA's guide installs the Spark's through Sync,
        // a desktop app, so a phone is not sent there
        for (const [text, href] of [
          [ui('Sur le Spark : installer Tailscale pour Linux', 'On the Spark: install Tailscale for Linux'),
            'https://tailscale.com/download/linux'],
          ...(device.phone || onBox ? [] : [[ui('Sur le Spark, avec NVIDIA Sync : le guide Tailscale de NVIDIA', 'On the Spark, with NVIDIA Sync: NVIDIA’s Tailscale guide'),
            'https://build.nvidia.com/spark/connect-to-your-spark/tailscale']]),
          [onBox ? ui('Sur ton téléphone ou ton ordinateur : l’app Tailscale', 'On your phone or computer: the Tailscale app')
            : ui('Sur cet appareil : l’app Tailscale', 'On this device: the Tailscale app'), 'https://tailscale.com/download'],
        ]) {
          const a = node('a', text);
          a.href = href;
          a.target = '_blank';
          a.rel = 'noopener noreferrer';
          how.append(a);
        }
        return {
          title: device.phone ? ui('Parler depuis cet appareil', 'Talk from this device') : title,
          wait: true,
          body: [
            node(
              'p',
              onBox
                ? ui(
                    'Installe Tailscale, gratuit, sur le Spark et sur ton téléphone ou ton ordinateur, avec le même compte. Cette page passe ensuite toute seule à l’étape suivante.',
                    'Install Tailscale, free, on the Spark and on your phone or computer, with the same account. This page then moves on to the next step by itself.',
                  )
                : ui(
                    'Installe Tailscale, gratuit, sur le Spark et sur cet appareil, avec le même compte. Cette page passe ensuite toute seule à l’étape suivante.',
                    'Install Tailscale, free, on the Spark and on this device, with the same account. This page then moves on to the next step by itself.',
                  ),
            ),
            how,
          ],
        };
      }
      if (!ts.running)
        return {
          title: onBox ? title : ui('Démarrer Tailscale sur le Spark', 'Start Tailscale on the Spark'),
          wait: true,
          body: [
            node(
              'p',
              ui('Tailscale est installé sur le Spark, mais arrêté ou déconnecté.', 'Tailscale is installed on the Spark, but stopped or signed out.'),
            ),
            ...notes,
            node('p', ui('Lance sur le Spark :', 'Run on the Spark:')),
            commandBox('sudo tailscale up', ui('Commande Tailscale', 'Tailscale command')),
            node(
              'p',
              ui(
                'S’il affiche un lien de connexion, ouvre-le. La page se met à jour toute seule.',
                'If it shows a sign-in link, open it. This page updates by itself.',
              ),
              'soft',
            ),
            waiting(ui('En attente de Tailscale…', 'Waiting for Tailscale…')),
          ],
        };
      if (ts.url) {
        const href = ts.url + '#live',
          body = [];
        if (ts.public?.length && !ts.url_public)
          body.push(
            node(
              'p',
              ui(
                `Attention : le cockpit est aussi public sur Internet par Tailscale Funnel (${ts.public.join(', ')}). N’importe qui peut atteindre sa page de connexion. Désactive Funnel pour cette adresse dans Tailscale.`,
                `Warning: the cockpit is also public on the internet through Tailscale Funnel (${ts.public.join(', ')}). Anyone can reach its sign-in page. Turn Funnel off for that address in Tailscale.`,
              ),
              'warn',
            ),
          );
        body.push(
          ts.url_public
            ? node(
                'p',
                ui(
                  'Attention : cette adresse est publique sur Internet (Tailscale Funnel). N’importe qui peut atteindre la page de connexion du cockpit. Désactive Funnel pour ce port dans Tailscale.',
                  'Warning: this address is public on the internet (Tailscale Funnel). Anyone can reach the cockpit’s sign-in page. Turn Funnel off for this port in Tailscale.',
                ),
                'warn',
              )
            : node(
                'p',
                ui(
                  'Ton Spark a une adresse HTTPS privée sur ton tailnet. Le micro y marche.',
                  'Your Spark has a private HTTPS address on your tailnet. The microphone works there.',
                ),
              ),
          withCode(opener(ui('Ouvrir Live en HTTPS', 'Open Live over HTTPS'), href)),
          node('p', href, 'address'),
          node(
            'p',
            ui(
              'Le lien te connecte tout seul à cette adresse, sans clé à retaper.',
              'The link signs you in at that address by itself, no key to type again.',
            ),
            'soft',
          ),
        );
        if (onBox)
          body.push(
            node(
              'p',
              ui(
                `Ouvre cette adresse sur ton téléphone ou ton ordinateur, avec l’app Tailscale dans le même tailnet (${net}).`,
                `Open this address on your phone or computer, with the Tailscale app in the same tailnet (${net}).`,
              ),
              'soft',
            ),
          );
        else
          body.push(
            node(
              'p',
              here.tailnet
                ? ui(
                    'Tu es connecté par Tailscale : ce lien s’ouvre aussi sur cet appareil.',
                    'You are connected through Tailscale: this link opens on this device too.',
                  )
                : ui(
                    `Il faut l’app Tailscale sur cet appareil, dans le même tailnet que le Spark (${net}). Si le lien ne s’ouvre pas, vérifie que l’option DNS de Tailscale (« Use Tailscale DNS ») est activée dans l’app.`,
                    `This device needs the Tailscale app, in the same tailnet as the Spark (${net}). If the link does not open, make sure Tailscale’s DNS option (“Use Tailscale DNS”) is on in the app.`,
                  ),
              'soft',
            ),
          );
        body.push(
          node(
            'p',
            ui(
              'La première ouverture peut prendre quelques secondes, le temps que Tailscale prépare le certificat.',
              'The first opening can take a few seconds, while Tailscale prepares the certificate.',
            ),
            'soft',
          ),
        );
        if (ts.relay_cmd) {
          const more = node('details', '', 'more'),
            summary = node('summary', ui('Et l’onglet Agent sur cette adresse ?', 'And the Agent tab on this address?'));
          more.append(
            summary,
            node(
              'p',
              ui('Il lui faut une règle de plus, une fois, sur le Spark :', 'It needs one more rule, once, on the Spark:'),
              'soft',
            ),
            commandBox(ts.relay_cmd, ui('Commande Tailscale de l’onglet Agent', 'Tailscale command for the Agent tab')),
          );
          more.ontoggle = () => more.open && fitCommands();
          body.push(more);
        }
        return { title: onBox ? title : ui('Ouvrir Live en HTTPS avec Tailscale', 'Open Live over HTTPS with Tailscale'), body };
      }
      if (ts.cmd) {
        const body = [
          node(
            'p',
            ui(
              'Une seule commande, une seule fois, sur le Spark : dans son terminal ou en SSH. Elle reste après un redémarrage, et l’adresse reste privée, visible seulement sur ton tailnet.',
              'One command, once, on the Spark: in its terminal or over SSH. It stays after a restart, and the address stays private, visible on your tailnet only.',
            ),
          ),
          ...notes,
          commandBox(ts.cmd, ui('Commande Tailscale', 'Tailscale command')),
        ];
        if (!ts.https)
          body.push(
            node(
              'p',
              ui(
                'HTTPS n’est pas encore activé sur ton tailnet : la commande affichera un lien pour l’activer, réservé au propriétaire ou à un admin du tailnet. Si elle s’arrête sans créer la règle, relance-la une fois HTTPS activé. Le nom du Spark sera alors inscrit dans le registre public des certificats, sans donner d’accès à personne.',
                'HTTPS is not enabled on your tailnet yet: the command shows a link to enable it, for the tailnet owner or an admin. If it ends without making the rule, run it again once HTTPS is on. The Spark’s name then goes into the public certificate log, without giving anyone access.',
              ),
              'soft',
            ),
          );
        const future = node('p', ui('Ton lien sera : ', 'Your link will be: '));
        future.append(node('span', ts.future + '#live', 'address'));
        body.push(
          future,
          waiting(
            ui(
              'En attente de la règle Tailscale… Le lien s’affichera ici dès qu’elle sera en place.',
              'Waiting for the Tailscale rule… The link shows up here as soon as it is in place.',
            ),
          ),
        );
        return { title: onBox ? title : ui('Ton adresse HTTPS privée avec Tailscale', 'Your private HTTPS address with Tailscale'), wait: true, body };
      }
      const dns = node('a', ui('Ouvrir la page DNS de la console Tailscale', 'Open the DNS page of the Tailscale console'));
      dns.href = 'https://login.tailscale.com/admin/dns';
      dns.target = '_blank';
      dns.rel = 'noopener noreferrer';
      return {
        title,
        wait: true,
        body: ts.name
          ? [
              node(
                'p',
                ui(
                  'Aucun des ports que la page propose n’est libre avec le port suivant, dont l’onglet Agent a besoin. Choisis un port libre P dont P + 1 est libre aussi, puis lance sur le Spark, en remplaçant P :',
                  'None of the ports this page offers is free together with the next port, which the Agent tab needs. Pick a free port P whose P + 1 is free too, then run on the Spark, replacing P:',
                ),
              ),
              node('p', 'sudo tailscale serve --bg --https=P http://127.0.0.1:' + settings.port, 'address'),
            ]
          : [
              node(
                'p',
                ui(
                  'Active MagicDNS et HTTPS dans la console Tailscale, puis reviens ici : la page se met à jour toute seule.',
                  'Turn on MagicDNS and HTTPS in the Tailscale console, then come back here: this page updates by itself.',
                ),
              ),
              dns,
            ],
      };
    }
    function syncWay(r) {
      const sync = r.sync || {},
        app = sync.app,
        title = ui('Avec NVIDIA Sync', 'With NVIDIA Sync');
      const code = codeArea();
      const relay = r.relay_port
        ? node(
            'p',
            ui(
              `Pour l’onglet Agent par Sync, ajoute aussi une appli sur le port ${r.relay_port}, de la même façon.`,
              `For the Agent tab through Sync, add an app on port ${r.relay_port} too, the same way.`,
            ),
            'soft',
          )
        : null;
      if (app?.name && app.shown === false)
        return {
          title,
          body: [
            node(
              'p',
              ui(
                `Ton appli « ${app.name} » est masquée dans le menu de NVIDIA Sync : rends-la visible dans Settings, puis Custom, puis ouvre-la depuis le menu.`,
                `Your app “${app.name}” is hidden in the NVIDIA Sync menu: show it again in Settings, then Custom, then open it from the menu.`,
              ),
            ),
            code,
            ...(relay ? [relay] : []),
          ],
        };
      if (app?.name) {
        if (app.live)
          return {
            title,
            body: [
              node(
                'p',
                ui(
                  `Dans NVIDIA Sync, clique sur « ${app.name} » : Live s’ouvre sur localhost, où le micro marche.`,
                  `In NVIDIA Sync, click “${app.name}”: Live opens on localhost, where the microphone works.`,
                ),
              ),
              code,
              ...(relay ? [relay] : []),
            ],
          };
        if (app.open)
          return {
            title,
            body: [
              node(
                'p',
                ui(
                  `Dans NVIDIA Sync, clique sur « ${app.name} », puis sur Alzeo Live. Sync ouvre le cockpit sur localhost, où le micro marche.`,
                  `In NVIDIA Sync, click “${app.name}”, then Alzeo Live. Sync opens the cockpit on localhost, where the microphone works.`,
                ),
              ),
              node(
                'p',
                ui(
                  `Pour arriver directement sur Live : dans Sync, modifie « ${app.name} » et écris live dans « Auto open in browser at the following path ».`,
                  `To land on Live directly: in Sync, edit “${app.name}” and type live in “Auto open in browser at the following path”.`,
                ),
                'soft',
              ),
              code,
              ...(relay ? [relay] : []),
            ],
          };
        // the app exists but Sync opens no browser for it
        return {
          title,
          body: [
            node(
              'p',
              ui(
                `Dans NVIDIA Sync, modifie « ${app.name} » : coche « Auto open in browser at the following path » et écris live. Clique ensuite sur « ${app.name} » : Live s’ouvre sur localhost, où le micro marche.`,
                `In NVIDIA Sync, edit “${app.name}”: tick “Auto open in browser at the following path” and type live. Then click “${app.name}”: Live opens on localhost, where the microphone works.`,
              ),
            ),
            code,
            ...(relay ? [relay] : []),
          ],
        };
      }
      const steps = node('ol', '', 'steps');
      for (const text of [
        ...(sync.paired
          ? []
          : [ui('Ajoute d’abord ce Spark dans NVIDIA Sync, si ce n’est pas fait.', 'Add this Spark to NVIDIA Sync first, if it is not there yet.')]),
        ui('Dans NVIDIA Sync : Settings, puis Custom, puis Add New.', 'In NVIDIA Sync: Settings, then Custom, then Add New.'),
        ui(`Name : Alzeo. Port : ${settings.port}.`, `Name: Alzeo. Port: ${settings.port}.`),
        ui(
          'Coche « Auto open in browser at the following path » et écris : live',
          'Tick “Auto open in browser at the following path” and type: live',
        ),
        ui('Laisse Launch Script vide, puis clique sur Add.', 'Leave Launch Script empty, then click Add.'),
        ui(
          'Clique sur Alzeo dans le menu de Sync : Live s’ouvre sur localhost, le micro y marche.',
          'Click Alzeo in the Sync menu: Live opens on localhost, where the microphone works.',
        ),
      ])
        steps.append(node('li', text));
      return {
        title,
        body: [
          node(
            'p',
            sync.paired
              ? ui(
                  'Ce Spark est relié à NVIDIA Sync. Ajoute Alzeo à ses applis, une seule fois :',
                  'This Spark is paired with NVIDIA Sync. Add Alzeo to its apps, once:',
                )
              : ui(
                  'Si cet ordinateur a NVIDIA Sync (Windows, macOS, Ubuntu), ajoute Alzeo à ses applis, une seule fois :',
                  'If this computer has NVIDIA Sync (Windows, macOS, Ubuntu), add Alzeo to its apps, once:',
                ),
          ),
          steps,
          code,
          ...(relay ? [relay] : []),
        ],
      };
    }
    function sshWay() {
      const fields = node('div', '', 'guide-fields');
      const field = (key, title, value) => {
        const label = node('label', title),
          input = node('input');
        input.autocomplete = 'off';
        input.spellcheck = false;
        input.autocapitalize = 'off';
        input.dataset.key = key;
        input.value = sshDraft[key] ?? value;
        input.oninput = () => {
          sshDraft[key] = input.value;
          update();
        };
        label.append(input);
        fields.append(label);
        return input;
      };
      const user = field('user', ui('Compte SSH du Spark', 'Spark SSH account'), settings.account);
      const host = field('host', ui('Nom ou IP du Spark', 'Spark name or IP'), location.hostname.replace(/^\[|\]$/g, ''));
      const remote = field('remote', ui('Port du cockpit', 'Cockpit port'), settings.port);
      const local = field('local', ui('Port sur cet appareil', 'Port on this device'), settings.port >= 1024 ? settings.port : 32142);
      remote.inputMode = local.inputMode = 'numeric';
      const box = commandBox('', ui('Commande SSH', 'SSH command')),
        cmd = box.querySelector('textarea'),
        copy = box.querySelector('button'),
        note = box.querySelector('[role="status"]'),
        link = node('a');
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      function update() {
        const valid = (f, ok) => {
          f.setAttribute('aria-invalid', String(!ok));
          return ok;
        };
        const u = user.value.trim(),
          h = host.value.trim().replace(/^\[(.*)\]$/, '$1');
        const port = (input, min) =>
          /^\d{1,5}$/.test(input.value) && Number(input.value) >= min && Number(input.value) <= 65535;
        let okHost =
          /^[a-z0-9.-]{1,253}$/i.test(h) &&
          h.split('.').every((p) => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/i.test(p));
        if (h.includes(':') && /^[a-f0-9:]{2,39}$/i.test(h))
          try {
            okHost = !!new URL('http://[' + h + ']').hostname;
          } catch {}
        if (/^[0-9.]+$/.test(h))
          okHost =
            okHost &&
            h.split('.').length === 4 &&
            h.split('.').every((p) => /^(?:0|[1-9]\d{0,2})$/.test(p) && +p <= 255);
        const ok = [
          valid(user, /^[a-z_][a-z0-9_.-]{0,63}$/i.test(u)),
          valid(host, okHost),
          valid(remote, port(remote, 1)),
          valid(local, port(local, 1024)),
        ].every(Boolean);
        cmd.value = ok
          ? 'ssh -N -T -a -x -o ExitOnForwardFailure=yes -L 127.0.0.1:' +
            Number(local.value) +
            ':127.0.0.1:' +
            Number(remote.value) +
            ' -- ' +
            u +
            '@' +
            h
          : '';
        copy.disabled = !ok;
        link.setAttribute('aria-disabled', String(!ok));
        link.removeAttribute('href');
        link.textContent = '';
        if (ok) {
          link.href = 'http://127.0.0.1:' + Number(local.value) + '/#live';
          link.textContent = link.href;
        }
        note.textContent = ok ? '' : ui('Vérifie les champs signalés.', 'Check the highlighted fields.');
        requestAnimationFrame(fitCommands);
      }
      function step(n, label) {
        const el = node('h4');
        el.append(node('span', n), label);
        return el;
      }
      update();
      return {
        title: ui('Avec un tunnel SSH', 'With an SSH tunnel'),
        body: [
          step(1, ui('Vérifie les informations de connexion', 'Check the connection details')),
          fields,
          step(2, ui('Colle cette commande dans le terminal de cet appareil', 'Paste this command in a terminal on this device')),
          box,
          node(
            'p',
            ui(
              'Laisse ce terminal ouvert. Une fois connecté, il reste normalement vide. Si le port est occupé, change le port local et recopie la commande.',
              'Leave this terminal open. It usually stays blank once connected. If the port is busy, change the local port and copy the command again.',
            ),
            'soft',
          ),
          step(3, ui('Ouvre Live et autorise le micro au démarrage', 'Open Live and allow microphone access when you start')),
          link,
          codeArea(),
          node(
            'p',
            ui(
              'Reconnecte-toi au cockpit si nécessaire. Pour fermer le tunnel, reviens au terminal et fais Ctrl+C.',
              'Sign in to the cockpit again if prompted. Press Ctrl+C in the terminal to close the tunnel.',
            ),
            'soft',
          ),
        ],
      };
    }
    function guide() {
      const area = $('#ssh');
      const blocked = !window.isSecureContext;
      if (blocked && !settings) return;
      $('.live-body').hidden = blocked;
      area.hidden = !blocked;
      if (!blocked) return watchReach(false);
      const r = settings.reach || {},
        ts = r.tailscale || {},
        sync = r.sync || {},
        here = r.here || {};
      const ways = [],
        way = (key, w) => ({ ...w, key });
      if (here.box) ways.push(way('box', onBoxWay(r)), way('ts', tailscaleWay(r, true)));
      else if (device.phone) ways.push(way('ts', tailscaleWay(r)));
      else {
        const t = way('ts', tailscaleWay(r)),
          s = way('sync', syncWay(r)),
          h = way('ssh', sshWay());
        // a link ready comes first; then NVIDIA Sync when this Spark is paired with it (an app to add in its
        // settings, no terminal); then Tailscale, installed or unread; the SSH tunnel last of all but alone
        if (ts.url) ways.push(t, s, h);
        else if (sync.app || sync.paired) ways.push(s, t, h);
        else if (ts.installed !== false) ways.push(t, s, h);
        else ways.push(h, s, t);
      }
      // a redraw (the box's answer changed) keeps what the person was doing: the sections they opened, the field they
      // were typing in (its text is kept by sshDraft)
      const opened = new Set([...area.querySelectorAll('details.way[open]')].map((d) => d.dataset.key)),
        inGuide = area.contains(root.activeElement),
        focused = inGuide ? root.activeElement.dataset.key || null : null,
        idle = !document.activeElement || document.activeElement === document.body;
      const sections = ways.map((way, i) => {
        if (i === 0) {
          const section = node('section', '', 'way first'),
            h3 = node('h3', way.title);
          // the simplest of several; an SSH tunnel first is only the one way left, no simpler than a terminal
          if (ways.length > 1 && way.key !== 'ssh') h3.append(node('span', ui('Le plus simple', 'Simplest'), 'badge'));
          section.append(h3, ...way.body);
          return section;
        }
        const details = node('details', '', 'way'),
          summary = node('summary');
        summary.append(node('h3', way.title));
        details.append(summary, ...way.body);
        details.dataset.key = way.key;
        details.open = opened.has(way.key);
        // a command box measured while its section is closed has no height: measured again once it opens
        details.ontoggle = () => details.open && fitCommands();
        return details;
      });
      area.replaceChildren(
        node('h2', ui('Utiliser le micro de cet appareil', 'Use this device’s microphone')),
        node(
          'p',
          ui(
            'Ton navigateur n’autorise le micro qu’en HTTPS ou sur localhost, pas sur cette adresse HTTP. Voici comment ouvrir Live depuis cet appareil :',
            'Your browser allows the microphone only over HTTPS or on localhost, not on this HTTP address. Here is how to open Live from this device:',
          ),
        ),
        ...sections,
        ...(device.phone
          ? [
              node(
                'p',
                ui(
                  'Sur un ordinateur, NVIDIA Sync ou un tunnel SSH marchent aussi : ouvre cette page sur un ordinateur.',
                  'On a computer, NVIDIA Sync or an SSH tunnel work too: open this page on a computer.',
                ),
                'soft',
              ),
            ]
          : []),
      );
      if (focused) area.querySelector(`input[data-key="${focused}"]`)?.focus({ preventScroll: true });
      requestAnimationFrame(fitCommands);
      // the monospace face may come in after the first measure, the shadow root's style too, and a narrower or wider
      // guide rewraps the text: measured again whenever its width changes (a desktop's first screen showed boxes
      // twice as tall as their text, 2026-12-31)
      document.fonts?.ready.then(() => visible && fitCommands());
      if (!guide.width && window.ResizeObserver) {
        guide.width = { last: 0 };
        new ResizeObserver(() => {
          if (area.clientWidth !== guide.width.last && !window.isSecureContext && visible) {
            guide.width.last = area.clientWidth;
            fitCommands();
          }
        }).observe(area);
      }
      let said = area.parentNode.querySelector('#ssh-said');
      if (!said) {
        said = node('p', '', 'sr-only');
        said.id = 'ssh-said';
        said.setAttribute('role', 'status');
        area.after(said);
      }
      if (ts.url && guide.waited) {
        said.textContent = ui('Ton adresse HTTPS est prête : ', 'Your HTTPS address is ready: ') + ts.url + '#live';
        // the link takes the focus that was in the guide or nowhere, never a field a person is typing in
        if (!focused && (inGuide || idle)) area.querySelector('a.cta')?.focus({ preventScroll: true });
      }
      guide.waited = !ts.url && ways.some((w) => w.wait);
      watchReach(ways.some((w) => w.wait));
    }

    const size = (n, unit = 1) => {
      if (!Number.isFinite(n)) return ui('Inconnu', 'Unknown');
      const bytes = n * unit;
      const gb = bytes >= 1024 ** 3;
      const value = Number((bytes / (gb ? 1024 ** 3 : 1024 ** 2)).toFixed(2));
      return value.toLocaleString(surface.lang) + ' ' + (gb ? ui('Gio', 'GiB') : ui('Mio', 'MiB'));
    };
    const ram = (n) => size(n, 1024 ** 2);
    const profileName = (tuple) =>
      tuple
        ? tuple[0].toUpperCase() +
          ' · ' +
          ({ compact: 'Compact', shared: ui('Équilibré', 'Balanced'), dedicated: 'Maximal' }[tuple[1]] ||
            tuple[1])
        : '';
    const laneName = (lane) =>
      lane === 'mistral-5-nano' ? 'Mistral 5 Nano' : lane || ui('Aucune lane', 'No lane');
    function clearNotice() {
      $('#live-notice').replaceChildren();
      $('#live-notice').hidden = true;
    }
    function notice(...items) {
      $('#live-notice').replaceChildren(...items);
      $('#live-notice').hidden = false;
    }
    function explain(code) {
      const errors = {
        custom_profile: ui(
          'Le service Nano contient des réglages personnels. Live les a conservés. Vérifie le profil dans Lanes.',
          'Your Nano service has custom settings. Live left them intact. Review the profile in Lanes.',
        ),
        profile_changed: ui(
          'Le profil Nano a changé. Vérifie-le puis réessaie.',
          'The Nano profile changed. Review it and try again.',
        ),
        gate_busy: ui(
          'Un changement est déjà en cours. Réessaie quand il sera terminé.',
          'A change is underway. Try again when it finishes.',
        ),
        start_unknown: ui(
          'Vérifie le démarrage du modèle dans Lanes.',
          'Check that the model started in Lanes.',
        ),
        stop_unknown: ui('L’arrêt reste à confirmer dans Lanes.', 'Check that the model stopped in Lanes.'),
        proxy_unavailable: ui(
          'Le proxy local est indisponible. Vérifie son état dans Services.',
          'The local proxy is unavailable. Check its status in Services.',
        ),
        insufficient_room: ui(
          'La mémoire disponible ne suffit plus. Libère de la mémoire, puis réessaie.',
          'There is no longer enough memory. Free up some space in RAM and try again.',
        ),
        memory: ui(
          'La mémoire disponible ne suffit pas. Ferme les applications inutilisées puis réessaie.',
          'Not enough memory. Close unused apps and try again.',
        ),
        disk: ui(
          'Vérifie l’espace libre pour le modèle, Docker et Live avant de réessayer.',
          'Check free space for the model, Docker and Live before retrying.',
        ),
        opencode_off: ui(
          'Autorise OpenCode pour Live dans le récapitulatif.',
          'Allow OpenCode for Live on the setup screen.',
        ),
        build_memory: ui(
          'L’installation a besoin de mémoire pendant que le modèle actuel tourne encore. Libère de la mémoire ou arrête la lane dans Lanes avant de réessayer.',
          'Setup needs memory while the current model is still running. Free some memory or stop the model in Lanes before retrying.',
        ),
        dependencies: ui(
          'Des prérequis sont manquants. Consulte le récapitulatif.',
          'Some requirements are missing. Review setup.',
        ),
        protections: ui(
          'Les protections ont changé. Vérifie le récapitulatif.',
          'Protection settings changed. Review setup.',
        ),
        blocked: ui(
          'Le cockpit a refusé la bascule. Consulte Lanes.',
          'The cockpit could not switch. Check Lanes.',
        ),
        side_busy: ui(
          'Arrête les services OCR ou Clipstral actifs dans Lanes avant de lancer Live.',
          'Stop any active OCR or Clipstral services in Lanes before starting Live.',
        ),
        other_engine: ui(
          'Arrête la lane non textuelle depuis Lanes avant de lancer Live.',
          'Stop the non-text lane in Lanes before starting Live.',
        ),
        unknown_profile: ui(
          'Le profil de Nano n’est pas reconnu. Vérifie-le dans Lanes.',
          'Nano’s profile was not recognized. Check it in Lanes.',
        ),
        nano_repair: ui(
          'Vérifie les fichiers de Nano et son moteur dans Lanes.',
          'Check Nano’s files and engine in Lanes.',
        ),
        install_unit: ui(
          'Le service Nano n’a pas pu être préparé. Vérifie que cette machine de 128 Go a une installation complète du cockpit.',
          'Could not prepare the Nano service. Check the full cockpit installation on this 128 GB machine.',
        ),
        wrong_engine: ui(
          'Live a besoin du moteur Alzeo avec Nano en Compact 256K. Vérifie la lane qui tourne.',
          'Live needs Nano on the Alzeo engine in Compact 256K. Check the running lane.',
        ),
        mtp_unavailable: ui(
          'Le moteur n’a pas confirmé le mode MTP3. Vérifie Nano dans Lanes.',
          'The engine did not confirm MTP3. Check Nano in Lanes.',
        ),
        install_failed: ui(
          'La préparation a échoué. Vérifie la connexion et l’espace disque. Un nouvel essai réutilise les fichiers vérifiés.',
          'Setup failed. Check your connection and free space. Retrying reuses verified files.',
        ),
        project: ui(
          'Choisis un dossier existant dans ton dossier personnel sur le Spark, ou laisse le champ vide.',
          'Choose an existing folder under your home directory on the Spark or leave it blank.',
        ),
        state_changed: run?.restore
          ? ui(
              'La configuration a changé. Vérifie les réglages dans Lanes avant de choisir de les garder.',
              'The setup changed. Check Lanes before choosing to keep it.',
            )
          : ui(
              'La configuration a changé. Vérifie l’état des lanes avant de réessayer.',
              'Configuration changed. Check the lanes before trying again.',
            ),
        nano_restarted: ui(
          'Nano a redémarré depuis la session Live. Vérifie le changement avant de confirmer.',
          'Nano restarted since the Live session. Review the change before confirming.',
        ),
        review_restore: ui(
          'Choisis de restaurer ou de garder la configuration avant de continuer.',
          'Restore or keep the current setup before continuing.',
        ),
        dry: ui(
          'Le cockpit est en mode simulation. Live ne peut pas démarrer.',
          'The cockpit is in dry run mode. Live cannot start.',
        ),
        pending_update: ui(
          'Termine la mise à jour en attente dans Lanes, puis réessaie.',
          'Finish the pending update in Lanes and try again.',
        ),
        installer_busy: ui('Une installation est en cours.', 'Installation in progress.'),
        job_busy: ui(
          'Le cockpit termine une action. Réessaie dans un instant.',
          'The cockpit is finishing an action. Try again shortly.',
        ),
        warm_agent: ui(
          'OpenCode n’a pas confirmé le test des outils. Vérifie que Nano répond, puis réessaie.',
          'OpenCode could not confirm the tool check. Check that Nano responds and try again.',
        ),
        warm_audio: ui(
          'Le test de la voix locale a échoué avant l’ouverture du micro. Réessaie la préparation.',
          'The local speech check failed before the microphone opened. Try preparing Live again.',
        ),
        warm_voice: ui(
          'Nano n’a pas terminé le test des consignes vocales. Attends la fin des autres requêtes, puis réessaie.',
          'Nano could not finish the voice instruction check. Wait for other requests to finish and try again.',
        ),
        dialog: ui(
          'OpenCode ou Nano n’a pas terminé son préchauffage. Vérifie la lane et les réglages OpenCode.',
          'OpenCode or Nano could not warm up. Check the lane and OpenCode settings.',
        ),
        in_use: ui('Live est déjà utilisé sur ce Spark.', 'Live is in use on this Spark.'),
      };
      if (errors[code]) return errors[code];
      if (
        [
          'state_stale',
          'state_unknown',
          'not_ready',
          'not_startable',
          'counts_unknown',
          'counts_stale',
          'memory_unknown',
          'room_unknown',
        ].includes(code)
      )
        return ui(
          'Le cockpit attend des mesures fiables. Réessaie dans un instant.',
          'The cockpit needs fresh readings. Try again shortly.',
        );
      return (
        ui(
          'Live n’est pas prêt. Vérifie le cockpit puis réessaie.',
          'Live is not ready. Check the cockpit and try again.',
        ) + (typeof code === 'string' && /^[a-z0-9_]{2,45}$/.test(code) ? ' (' + code + ')' : '')
      );
    }
    function problem(e) {
      if (!visible) return;
      const text = explain(e?.message);
      info.textContent = text;
      // refresh() rewrites #info on every live event; keep the error readable.
      if (active) {
        active.alert = text;
        active.alertUntil = performance.now() + 8000;
      }
      controls();
    }
    // Unknown counts arrive as null: never show 0 or NaN.
    function waitCount(p) {
      const n = [p.requests, p.proxy];
      return n.some((v) => !Number.isFinite(v)) ? ui('à vérifier', 'checking') : String(Math.max(...n));
    }
    function restoreCard(record) {
      const heading = node(
        'strong',
        ui('Revenir à la configuration précédente ?', 'Restore the previous setup?'),
      );
      const lines = [
        ui('Les requêtes en cours pourront se terminer.', 'Active requests will be allowed to finish.'),
      ];
      if (record.restarted) {
        heading.textContent = ui('Nano a redémarré', 'Nano has restarted');
        lines.push(
          ui(
            'Restaurer arrêtera cette nouvelle instance de Nano.',
            'Restoring will stop this new instance of Nano.',
          ),
        );
      }
      if (record.invalid) {
        heading.textContent = ui('Configuration de retour illisible', 'Previous setup unavailable');
        lines[0] = ui(
          'Le fichier previous.json ne peut plus être utilisé. Vérifie les réglages actuels dans Lanes avant de le retirer.',
          'Live cannot read previous.json. Check the current settings in Lanes before discarding it.',
        );
      } else if (record.changed)
        lines.push(
          ui('Rétablir le profil Nano ', 'Restore the Nano profile ') + profileName(record.profile) + '.',
        );
      if (!record.invalid) {
        if (record.lane) lines.push(ui('Relancer ', 'Start ') + laneName(record.lane) + '.');
        else lines.push(ui('Laisser les modèles à l’arrêt.', 'Leave models stopped.'));
      }
      const buttons = node('div', '', 'buttons');
      const apply = async (op) => {
        if (!visible || active || preparing || run?.active) return;
        const turn = ++cycle;
        clearTimeout(pollTimer);
        preparing = op;
        controls();
        for (const b of buttons.children) b.disabled = true;
        try {
          const data = { token: record.token };
          if (record.restarted && op === 'restore') data.stopRestarted = true;
          const response = await request(op, data);
          if (turn !== cycle || !visible) return;
          // Start must not reuse a completed review before the next status poll.
          run =
            op === 'restore'
              ? { active: true, session: response.session, stage: 'checking' }
              : { active: false, stage: 'idle' };
          clearNotice();
          info.textContent = '';
          refreshSoon(30);
        } catch (e) {
          if (turn !== cycle || !visible) return;
          problem(e);
          for (const b of buttons.children) b.disabled = false;
          refreshSoon(1200);
        } finally {
          if (turn === cycle) {
            preparing = null;
            drawStatus();
          }
        }
      };
      buttons.append(
        button(
          record.invalid
            ? ui('Retirer previous.json', 'Discard previous.json')
            : ui('Garder la configuration actuelle', 'Keep current setup'),
          () => apply('dismiss'),
          'text-btn',
        ),
      );
      if (!record.invalid) {
        const label = record.restarted
          ? ui('Arrêter Nano et restaurer', 'Stop Nano and restore')
          : ui('Restaurer', 'Restore');
        buttons.append(button(label, () => apply('restore'), 'small'));
      }
      notice(heading, node('p', lines.join(' ')), buttons);
    }
    function review(data, confirm) {
      const a = data.audio,
        n = data.nano,
        m = data.memory,
        install = n.install || !a.ready;
      const content = $('#review'),
        ok = $('#confirm-start');
      const title = install
        ? ui('Préparer Alzeo Live', 'Set up Alzeo Live')
        : ui('Avant de démarrer', 'Before starting');
      $('#summary-title').textContent = title;
      $('#review-alert').textContent = '';
      content.replaceChildren();
      const say = (text, style = '') => content.append(node('p', text, style));
      const item = (list, name, value, extra = '') => {
        const row = node('div', '', 'item'),
          left = node('span', name);
        if (extra) left.append(node('small', extra));
        row.append(left, node('strong', value));
        list.append(row);
      };
      const enabled = [];
      let reason = '';
      const requireCheck = (key, text) => {
        const label = node('label'),
          check = node('input');
        check.type = 'checkbox';
        check.onchange = update;
        enabled.push({ key, check });
        label.append(check, text);
        content.append(label);
      };
      const want = { switch: !data.loaded, install };
      say(
        ui(
          'Mistral 5 Nano sur le moteur Alzeo, MTP3 et profil Compact 256K.',
          'Mistral 5 Nano on the Alzeo engine with MTP3 and Compact 256K.',
        ),
      );
      if (data.lane && !data.loaded) {
        const from =
          laneName(data.lane) + (data.lane === 'mistral-5-nano' ? ' · ' + profileName(data.profile) : '');
        const counts = [data.traffic.requests, data.traffic.proxy];
        const count = counts.includes(null) ? ui('à vérifier', 'checking') : String(Math.max(...counts));
        say(
          ui('Après la fin des requêtes, Live arrêtera ', 'After active requests finish, Live will stop ') +
            from +
            ui(' et démarrera Nano. Requêtes en cours : ', ' and start Nano. Active requests: ') +
            count +
            '.',
          'warning',
        );
      }
      if (!data.loaded)
        say(
          ui(
            'La sélection au démarrage du Spark reste inchangée. À la fin, Live te proposera de restaurer la configuration précédente.',
            'Your Spark’s boot selection stays the same. Live will offer to restore the previous setup when you finish.',
          ),
          'soft',
        );
      if (n.newUnit)
        say(
          ui(
            'Le service Nano manquant sera installé sur ce Spark.',
            'The missing Nano service will be installed on this Spark.',
          ),
        );
      if (data.profile && !data.loaded && profileName(data.profile) !== profileName(['256k', 'compact'])) {
        say(
          ui(
            'Enregistre ton travail dans Agent. Les autres clients du Spark utiliseront aussi Nano tant que ce profil est chargé.',
            'Save any work in Agent. Other clients on this Spark will also use Nano while this profile is loaded.',
          ),
          'soft',
        );
      }
      const facts = node('div');
      facts.id = 'review-details';
      item(facts, ui('Mémoire disponible', 'Available memory'), ram(m.available));
      if (m.reclaim)
        item(
          facts,
          ui('Récupérable après arrêt, estimé', 'Estimated after stopping the lane'),
          '+ ' + ram(m.reclaim),
        );
      item(facts, ui('Mémoire nécessaire, estimée', 'Estimated memory needed'), ram(m.required));
      if (install) {
        item(
          facts,
          ui('Téléchargement estimé', 'Estimated download'),
          n.weights == null ? ui('À vérifier', 'Unknown') : size(n.weights + a.download),
          ui('Hors image Docker', 'Excludes the Docker image'),
        );
        if (n.combined?.length)
          item(
            facts,
            ui('Espace partagé', 'Shared storage'),
            ui(
              'Les besoins sur un même disque sont additionnés.',
              'Space needed on the same drive is added together.',
            ),
          );
        if (n.build)
          item(facts, ui('Espace Docker', 'Docker space'), size(n.build) + ' / ' + size(n.dockerFree));
        if (n.install)
          item(
            facts,
            ui('Poids Nano à récupérer', 'Nano files needed'),
            size(n.weights) + ' / ' + size(n.free),
          );
        if (!a.ready)
          item(
            facts,
            ui('Fichiers Live et compilation', 'Live files and build'),
            size(a.required) + ' / ' + size(a.free),
          );
        if (!a.ready && a.reclaimable > 0)
          item(
            facts,
            ui('Fichiers temporaires de Live à récupérer', 'Temporary Live space to reclaim'),
            size(a.reclaimable),
            ui('Déjà pris en compte dans l’estimation.', 'Already included in the estimate.'),
          );
        const details = node('details');
        details.append(node('summary', ui('Composants et licences', 'Components and licenses')));
        item(
          details,
          'Mistral 5 Nano',
          n.weights === 0 ? ui('Présent', 'Installed') : size(n.weights),
          'Mistral 5 Ecosystem Open-Weight License',
        );
        for (const v of [a.client, ...a.models]) {
          const label = v.download
            ? size(v.download)
            : v.reuse
              ? ui('À vérifier', 'To verify')
              : ui('Présent', 'Installed');
          item(details, v.id, label, v.license + ' · ' + size(v.size));
        }
        if (a.native)
          item(
            details,
            ui('Dépendances et outils de compilation', 'Dependencies and build tools'),
            size(a.native),
          );
        facts.append(details);
      }
      content.append(facts);
      if (install)
        say(
          ui(
            'Live réutilise les fichiers compatibles après vérification. La première installation peut prendre plusieurs minutes.',
            'Live checks and reuses compatible files. First-time setup can take several minutes.',
          ),
          'soft',
        );
      if (!m.fits) reason = m.fits == null ? 'room_unknown' : 'memory';
      if (m.beforeSwitch) {
        item(
          facts,
          ui('Mémoire nécessaire avant la bascule', 'Memory needed before switching'),
          ram(m.beforeSwitch),
        );
        if (m.beforeSwitch > m.available) reason = 'build_memory';
      }
      if ((n.install && n.fits !== true) || a.free < a.required) reason = 'disk';
      if (data.dry) reason = 'dry';
      if (a.missing.length) {
        reason = 'dependencies';
        say(a.missing.join(', '), 'warning');
        const deps = a.missing.filter((x) =>
          ['cmake', 'ninja-build', 'g++', 'curl', 'python3.12-venv'].includes(x),
        );
        if (deps.length) {
          say(
            ui(
              'Sur le Spark, installe les paquets manquants puis réessaie.',
              'Install these packages on the Spark and retry.',
            ),
          );
          content.append(node('code', 'sudo apt install ' + deps.join(' ')));
        }
      }
      if (data.warnings.length) {
        const warnings = data.warnings.map((x) =>
          x === 'memory-guard'
            ? ui('protection mémoire', 'memory guard')
            : ui('anti-gel du noyau', 'kernel anti-freeze'),
        );
        const panel = node(
          'div',
          ui(
            'Protections à vérifier avant de charger les modèles. ',
            'Review protections before loading the models. ',
          ) +
            warnings.join(' · ') +
            ui(
              '. La machine peut se bloquer si la mémoire sature.',
              '. If memory runs out the machine can freeze.',
            ),
          'warning',
        );
        panel.append(
          button(
            ui('Voir les protections', 'Review protections'),
            () => {
              summary.close();
              showView('machine');
              const target = document.getElementById(
                data.warnings.includes('memory-guard') ? 'bx-guard-label' : 'bx-freeze-label',
              );
              target?.scrollIntoView({ block: 'center' });
            },
            'text-btn',
          ),
        );
        content.append(panel);
        requireCheck(
          'allowWarnings',
          ui('Je souhaite continuer avec ces réglages.', 'Continue with the current settings.'),
        );
      }
      if (data.off)
        requireCheck(
          'allowOpenCode',
          ui(
            'Autoriser OpenCode 2 pour Live uniquement. L’onglet Agent et mon installation habituelle resteront inchangés.',
            'Allow OpenCode 2 for Live only. Keep the Agent tab and my regular installation unchanged.',
          ),
        );
      say(
        ui(
          'OpenCode pourra utiliser ses outils habituels dans ton projet. Les autorisations se confirment à l’écran. Seuls l’historique texte et les temps de chaque réponse, sans les mots, restent sur le Spark.',
          'OpenCode can use its usual tools in your project. Approve permissions on screen. Only the text history and each answer’s timings, without words, stay on the Spark.',
        ),
        'soft',
      );
      function update() {
        ok.disabled = !!reason || enabled.some((o) => !o.check.checked);
        $('#review-alert').textContent = reason ? explain(reason) : '';
      }
      ok.textContent = install
        ? ui('Installer et démarrer', 'Install and start')
        : !data.loaded
          ? ui('Basculer et démarrer', 'Switch and start')
          : ui('Démarrer', 'Start');
      ok.onclick = () => {
        if (ok.disabled) return;
        ok.disabled = true;
        for (const { key, check } of enabled) want[key] = check.checked;
        summary.close();
        confirm(want);
      };
      update();
      if (!go.disabled) go.focus({ preventScroll: true });
      summary.showModal();
      content.scrollTop = 0;
      summary.scrollTop = 0;
    }

    let page = 0;
    async function openHistory(offset = 0) {
      const token = ++page,
        entries = $('#entries');
      if (!archive.open) archive.showModal();
      entries.textContent = ui('Chargement…', 'Loading…');
      try {
        const result = await request('history', { offset });
        if (token !== page) return;
        entries.replaceChildren();
        const date = new Intl.DateTimeFormat(surface.lang, { dateStyle: 'medium', timeStyle: 'short' });
        for (const entry of result.sessions) {
          const line = node('div', '', 'archive-entry');
          const when = date.format(new Date(entry.started * 1000));
          const read = button(when, () => detail(entry.id, when), 'text-btn');
          const remove = button(
            ui('Effacer', 'Delete'),
            () => {
              const confirm = button(
                ui('Effacer définitivement', 'Delete permanently'),
                async () => {
                  confirm.disabled = true;
                  try {
                    await request('erase', { id: entry.id });
                    openHistory(offset);
                  } catch (e) {
                    if (token === page) line.replaceChildren(node('span', explain(e.message), 'error'));
                  }
                },
                'danger',
              );
              line.replaceChildren(
                button(ui('Annuler', 'Cancel'), () => openHistory(offset), 'text-btn'),
                confirm,
              );
            },
            'danger',
          );
          remove.disabled = !!run?.active;
          line.append(read, remove);
          entries.append(line);
        }
        if (!result.sessions.length)
          entries.append(node('p', ui('Aucune conversation.', 'No conversations.')));
        const pages = node('div', '', 'buttons');
        if (offset) pages.append(button(ui('Précédent', 'Previous'), () => openHistory(offset - 50)));
        if (result.more) pages.append(button(ui('Suite', 'Next'), () => openHistory(offset + 50)));
        entries.append(pages);
      } catch (e) {
        if (token === page) entries.textContent = explain(e.message);
      }
    }
    async function detail(id, when, after = 0) {
      const token = ++page,
        entries = $('#entries');
      if (!after)
        entries.replaceChildren(
          button(ui('Retour', 'Back'), () => openHistory(), 'text-btn'),
          node('h3', when),
        );
      try {
        const data = await request('detail', { id, after });
        if (token !== page) return;
        let row = null,
          role = null;
        // a sentence that completed an unfinished one takes its place, as on the live page
        const replaced = new Set(data.entries.filter((m) => m.k === 'user' && m.replaces != null).map((m) => m.replaces));
        for (const m of data.entries) {
          if (m.k === 'user' && replaced.has(m.id)) continue;
          if (m.k === 'user' || m.k === 'part') {
            const actor = m.k === 'user' ? ui('Toi', 'You') : 'Alzeo Live';
            const key = actor + '-' + m.id;
            if (role !== key) {
              entries.append(node('p', actor));
              role = key;
              row = node('div');
              entries.append(row);
            }
            row.append(m.text || '');
          } else if (m.k === 'file' || m.k === 'tool' || m.k === 'note' || m.k === 'error') {
            entries.append(node('small', (m.label || m.name || m.text || '') + '\n'));
            role = null;
          }
        }
        if (data.next)
          entries.append(
            button(ui('Lire la suite', 'Read more'), (e) => {
              e.currentTarget.remove();
              detail(id, when, data.next);
            }),
          );
      } catch (e) {
        if (token === page) entries.append(node('p', explain(e.message)));
      }
    }
    $('#history').onclick = () => openHistory();
    $('#archive-close').onclick = () => archive.close();
    archive.onclose = () => {
      page++;
      $('#entries').replaceChildren();
    };
    $('#review-close').onclick = () => summary.close();
    summary.addEventListener('close', () => {
      if (visible && !preparing && !active && !go.disabled) go.focus({ preventScroll: true });
    });
    const needsReply = () => run?.room?.permission || run?.room?.question;
    const canResume = () =>
      run?.stage === 'ready' && !!run.room && (!run.room.closing || needsReply()) && !run.room.attached;
    function checkDevices(s) {
      if (active !== s || !visible || s.closing) return;
      s.healthTimer = setTimeout(async () => {
        try {
          const latest = await request('status');
          if (active !== s || !visible || s.closing || latest.session !== s.session) return;
          run = latest;
          deviceNote();
        } catch {
          /* WebSocket is authoritative for the conversation and disconnects. */
        }
        checkDevices(s);
      }, 5000);
    }
    function deviceNote() {
      const local = run?.devices || {};
      const note = $('#device-note');
      const slow = Object.values(local).includes('cpu');
      const unavailable = Object.values(local).includes('unavailable');
      const recovering = Object.values(local).includes('recovering');
      note.hidden = !slow && !unavailable && !recovering && !run?.room?.writer_error;
      note.textContent = slow
        ? ui(
            'Audio sur CPU. Les réponses peuvent prendre un peu plus de temps.',
            'Using CPU audio. Replies may take a little longer.',
          )
        : '';
      if (recovering)
        note.textContent = ui(
          'L’audio redémarre sur le CPU. OpenCode reste actif.',
          'Restarting audio on the CPU. OpenCode is still running.',
        );
      if (unavailable)
        note.textContent =
          local.asr === 'unavailable'
            ? ui(
                'L’écoute a échoué. Termine Live et relance-le après la tâche en cours.',
                'Listening is unavailable. End Live and restart it after the current task.',
              )
            : ui(
                'La voix est indisponible. Les réponses restent à l’écran.',
                'Speech output is unavailable. Replies are still on screen.',
              );
      if (run?.room?.writer_error && !unavailable && !recovering)
        note.textContent = ui('L’historique local est incomplet.', 'Local history is incomplete.');
    }
    function drawStatus() {
      if (!visible) return;
      guide();
      if (!window.isSecureContext) return;
      if (!usable() && !run?.active) {
        $('#review-detached').hidden = $('#end-detached').hidden = true;
        info.textContent = micReason();
        return;
      }
      if (active) return;
      const p = run || {};
      if (reviewTurn && !p.active) reviewTurn = null;
      if (releasing && (p.session !== releasing.session || p.stage !== 'ready' || !p.room?.attached))
        releasing = null;
      const text = {
        checking: ui('Vérification du Spark…', 'Checking the Spark…'),
        install: ui('Installation de Live…', 'Installing Live…'),
        prepare: ui('Préparation du moteur Nano…', 'Preparing Nano’s engine…'),
        unit: ui('Installation du service Nano…', 'Installing Nano’s service…'),
        fetch: ui('Préparation des poids Nano…', 'Preparing Nano’s weights…'),
        waiting: ui('En attente des requêtes en cours', 'Waiting for active requests'),
        stopping: ui('Arrêt de la lane précédente…', 'Stopping the previous lane…'),
        profile: ui('Application du profil…', 'Applying the profile…'),
        starting: ui('Démarrage du modèle…', 'Starting the model…'),
        engine: ui('Chargement du modèle…', 'Loading the model…'),
        integrity: ui('Vérification des fichiers…', 'Checking files…'),
        asr: ui('Préparation de l’écoute…', 'Preparing to listen…'),
        tts: ui('Préparation de la voix…', 'Preparing speech…'),
        dialog: ui('Préchauffage d’OpenCode…', 'Warming up OpenCode…'),
        ready: releasing
          ? performance.now() < releasing.until
            ? ui('Déconnexion du micro…', 'Releasing the microphone…')
            : ui('Connexion micro encore active', 'Microphone connection still active')
          : canResume()
            ? needsReply()
              ? ui('OpenCode attend ta réponse', 'OpenCode needs your input')
              : ui('Session disponible', 'Session available')
            : p.room?.attached
              ? ui('Micro actif dans un autre onglet', 'Microphone active in another tab')
              : p.room?.closing
                ? ui('OpenCode termine le travail…', 'OpenCode is finishing the task…')
                : ui('Connexion…', 'Connecting…'),
        in_use: explain('in_use'),
      };
      surface.classList.toggle('working', !!p.active || !!preparing);
      state.textContent = preparing
        ? ui('Vérification…', 'Checking…')
        : p.active
          ? text[p.stage] || ui('Fin de session…', 'Finishing session…')
          : '';
      const detached = canResume();
      $('#end-detached').hidden = !(detached || (p.room?.closing && p.room.busy));
      $('#end-other').hidden = p.stage !== 'in_use';
      $('#review-detached').hidden = !(detached && p.room.permission);
      if (p.stage === 'waiting')
        info.textContent = ui('Requêtes en cours : ', 'Active requests: ') + waitCount(p);
      else if (releasing) info.textContent = releasing.why;
      else if (p.active && !detached) info.textContent = p.step || '';
      if (['finished', 'cancelled'].includes(p.stage) && !preparing) info.textContent = '';
      if (p.stage === 'failed' && !preparing) info.textContent = explain(p.reason);
      if (p.stage === 'in_use' && performance.now() <= endOtherUntil && p.started !== endOtherSince) {
        // another session now: the question was about the one before, asked again from the start
        endOtherUntil = 0;
        $('#end-other').textContent = ui('Terminer cette session', 'End that session');
      }
      if (p.stage === 'in_use') info.textContent = performance.now() > endOtherUntil ? inUse(p) : endOtherAsk();
      if (p.stage === 'restored')
        info.textContent = ui('Configuration restaurée.', 'Previous setup restored.');
      if (!p.active && p.restore && !preparing) restoreCard(p.restore);
      go.lastElementChild.textContent =
        releasing || detached
          ? ui('Reprendre', 'Resume')
          : p.stage === 'install'
            ? ui('Annuler l’installation', 'Cancel setup')
            : p.stage === 'waiting'
              ? ui('Annuler l’attente', 'Cancel wait')
              : ui('Démarrer', 'Start');
      deviceNote();
      controls();
    }
    let connecting = null,
      connectBy = 0;
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) connecting = null;
    });
    function refreshSoon(ms = 250) {
      clearTimeout(pollTimer);
      if (!visible || active || !window.isSecureContext) return;
      const turn = cycle;
      pollTimer = setTimeout(async () => {
        try {
          const latest = await request('status');
          if (active || !visible || turn !== cycle) return;
          capabilities.enabled = true;
          run = latest;
          if (run?.voice && run.active && speaker.value !== run.voice) {
            const language = Object.keys(profiles).find((k) => profiles[k].voices.includes(run.voice));
            if (language) {
              langSelect.value = language;
              selectLanguage();
              speaker.value = run.voice;
            }
          }
          drawStatus();
          if (!run.active) connecting = null;
          if (canResume() && connecting && connecting === run.session && !prefs.open && !archive.open) {
            connecting = null;
            if (performance.now() <= connectBy && !document.hidden && document.hasFocus())
              await startMic(run.session);
            else
              info.textContent = ui(
                'Tout est prêt. Touche Reprendre pour activer le micro.',
                'All set. Press Resume to enable the mic.',
              );
          }
          if (run?.active && !active)
            refreshSoon(
              releasing && performance.now() < releasing.until ? 400 : run.stage === 'ready' ? 1800 : 800,
            );
        } catch (e) {
          if (visible && turn === cycle && !active) {
            problem(e);
            refreshSoon(2600);
          }
        }
      }, ms);
    }
    async function begin(data, consent = {}) {
      if (!visible || active || preparing) return;
      const turn = ++cycle;
      const voice = speaker.value;
      const project = projects.value.trim();
      connectBy = performance.now() + 60000;
      preparing = 'start';
      info.textContent = '';
      clearNotice();
      drawStatus();
      try {
        const response = await request('start', { voice, project, consent: data.consent, ...consent });
        if (turn !== cycle || !visible) return;
        connecting = document.hidden ? null : response.session;
        run = { active: true, session: response.session, voice, stage: 'checking' };
        refreshSoon(30);
      } catch (e) {
        problem(e);
        refreshSoon();
      } finally {
        if (turn === cycle) {
          preparing = null;
          drawStatus();
        }
      }
    }
    async function handleClick(event) {
      // A fast tap after a transport loss can be reported as click 2 on
      // phones. That is a new Resume gesture, not a second microphone prompt.
      if (
        ending ||
        (event?.detail > 1 && (active?.resuming || (!active && !releasing && (canResume() || !run?.active))))
      )
        return;
      if (active) {
        if (!active.ready || active.reviewOnly) {
          end(active);
        } else requestEnd(active, active.session);
        return;
      }
      if (!visible || preparing || probe || prefs.open || !usable()) return;
      if (['waiting', 'install'].includes(run?.stage)) {
        // Lock the button and discard older polls that could redraw "Cancel wait".
        const turn = ++cycle;
        let failed = false;
        preparing = 'cancel';
        clearTimeout(pollTimer);
        state.textContent = ui('Annulation…', 'Cancelling…');
        controls();
        try {
          await request('cancel', { session: run.session });
          if (turn === cycle) connecting = null;
        } catch (e) {
          failed = true;
          if (turn === cycle) problem(e);
        } finally {
          if (turn === cycle) {
            preparing = null;
            if (failed) state.textContent = '';
            controls();
            refreshSoon(failed ? 1500 : 0);
          }
        }
        return;
      }
      if (canResume()) {
        await startMic(run.session, true);
        return;
      }
      if (run?.active) return;
      clearTimeout(pollTimer);
      const turn = ++cycle;
      preparing = 'plan';
      clearNotice();
      if (run) run.stage = 'idle';
      info.textContent = '';
      drawStatus();
      let data;
      try {
        data = await request('plan');
        if (turn !== cycle || !visible) return;
      } catch (e) {
        if (turn === cycle && visible) {
          problem(e);
          refreshSoon(1200);
        }
        return;
      } finally {
        if (turn === cycle) {
          preparing = null;
          drawStatus();
        }
      }
      if (run?.restore && (!data.loaded || run.restore.invalid)) {
        restoreCard(run.restore);
        info.textContent = explain('review_restore');
        return;
      }
      if (
        !data.loaded ||
        !data.audio.ready ||
        data.off ||
        !data.memory.fits ||
        data.warnings.length ||
        data.dry ||
        data.audio.missing.length
      ) {
        review(data, (answers) => begin(data, answers));
      } else await begin(data);
    }
    go.addEventListener('click', handleClick);
    async function show() {
      if (visible) return;
      visible = true;
      capabilities.enabled = false;
      controls();
      animation = requestAnimationFrame(animate);
      await loadSettings(++cycle);
    }
    async function loadSettings(id) {
      if (!visible || id !== cycle) return;
      try {
        // the box's Tailscale and NVIDIA Sync are read only for a page that may not use the microphone here
        const result = await request('info', { reach: !window.isSecureContext });
        if (id !== cycle || !visible) return;
        info.textContent = '';
        settings = result;
        run = result.status;
        capabilities.enabled = true;
        drawStatus();
        if (run?.active) refreshSoon(0);
      } catch (e) {
        if (visible && id === cycle) {
          problem(e);
          clearTimeout(pollTimer);
          pollTimer = setTimeout(() => loadSettings(id), 2000);
        }
      }
    }
    function hide() {
      visible = false;
      watchReach(false);
      cycle++;
      releasing = null;
      connecting = null;
      preparing = null;
      clearTimeout(pollTimer);
      cancelAnimationFrame(animation);
      stopCheck();
      stopPreview();
      for (const d of [archive, prefs, finish, summary]) d.close();
      if (active) end(active);
    }
    window.addEventListener('pagehide', hide);
    window.addEventListener('pageshow', () => {
      if (activeView === 'live') show();
    });
    setupChoices();
    return { show, hide };
  }
})();
