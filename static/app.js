// --- Music Player (Persistent Playlist + Clean F5 Resume) ---
const $ = (id) => document.getElementById(id);
  (() => {
    const getEl = (id) => document.getElementById(id);

    const bioTrackSelect = getEl("vibeTrackSelect");
    const bioPlayBtn = getEl("vibeAudioBtn");
    const bioLoopBtn = getEl("vibeLoopBtn");
    const bioVolRange = getEl("vibeVolumeRange");

    const chatTrackSelect = getEl("chatTrackSelect");
    const chatPlayBtn = getEl("chatAudioBtn");
    const chatLoopBtn = getEl("chatLoopBtn");
    const chatVolRange = getEl("chatVolumeRange");

    const toggleMusicPickerBtn = getEl("toggleMusicPickerBtn");
    const chatMusicDrawer = getEl("chatMusicDrawer");

    const customTrackName = getEl("customTrackName");
    const customUrlInput = getEl("customAudioUrl");
    const saveCustomTrackBtn = getEl("saveCustomTrackBtn");
    const customFileInput = getEl("customAudioFile");
    const customAudioStatus = getEl("customAudioStatus");

    const trackSelects = [chatTrackSelect, bioTrackSelect].filter(Boolean);
    const playBtns = [chatPlayBtn, bioPlayBtn].filter(Boolean);
    const loopBtns = [chatLoopBtn, bioLoopBtn].filter(Boolean);
    const volRanges = [chatVolRange, bioVolRange].filter(Boolean);

    if (trackSelects.length === 0 && playBtns.length === 0) return;

    const STORAGE_KEY_PLAYLIST = "wxs_custom_playlist_v2";
    const STORAGE_KEY_FEATURED_MAP = "wxs_featured_yt_map_v1";
    const STORAGE_KEY_TRACK = "wxs_vibe_track";
    const STORAGE_KEY_VOL = "wxs_vibe_vol";
    const STORAGE_KEY_LOOP = "wxs_vibe_loop";

    function readPersisted(key, fallback = "") {
      try {
        const v = localStorage.getItem(key);
        if (v !== null && v !== undefined && v !== "") return v;
      } catch {}
      try {
        if (window.name && window.name.startsWith("WXS_STATE:")) {
          const parsed = JSON.parse(window.name.slice("WXS_STATE:".length));
          if (parsed && parsed[key] !== undefined) return String(parsed[key]);
        }
      } catch {}
      return fallback;
    }

    function writePersisted(key, value) {
      const strVal = String(value);
      try {
        localStorage.setItem(key, strVal);
      } catch {}
      try {
        let stateObj = {};
        if (window.name && window.name.startsWith("WXS_STATE:")) {
          stateObj = JSON.parse(window.name.slice("WXS_STATE:".length)) || {};
        }
        stateObj[key] = strVal;
        window.name = "WXS_STATE:" + JSON.stringify(stateObj);
      } catch {}
    }

    const savedVol = readPersisted(STORAGE_KEY_VOL, "0.45");
    const savedSelectedId = readPersisted(STORAGE_KEY_TRACK, "freaks");
    let loopSingleTrack = readPersisted(STORAGE_KEY_LOOP, "true") !== "false";

    volRanges.forEach((r) => {
      r.value = savedVol;
    });

    let audioCtx = null;
    let seqTimer = null;
    let isPlaying = false;
    let activeKind = null;
    let ytPlayer = null;
    let ytReady = false;
    let pendingYtAction = null;
    let needsGestureToResume = false;
    const localFileTracks = new Map();

    const htmlAudio = new Audio();
    htmlAudio.loop = loopSingleTrack;
    htmlAudio.volume = parseFloat(savedVol) || 0.45;

    const featuredTracks = {
      freaks: { label: "Surf Curse - Freaks", youtubeId: "NfMegACVJQw" },
      mean_to_be: { label: "Mean to Be", youtubeId: "xUxmlqU0b2M" },
      on_top: { label: "On Top", youtubeId: "" },
      electrosouls: { label: "ELECTROSOULS", youtubeId: "" },
      s0n6f0rmyd34th: { label: "S0N6F0RMYD34TH", youtubeId: "" },
      nuts: { label: "NUTS", youtubeId: "" },
    };

    try {
      const savedFeat = JSON.parse(readPersisted(STORAGE_KEY_FEATURED_MAP, "{}") || "{}");
      if (savedFeat && typeof savedFeat === "object") {
        Object.keys(savedFeat).forEach((k) => {
          if (featuredTracks[k] && typeof savedFeat[k] === "string") {
            featuredTracks[k].youtubeId = savedFeat[k];
          }
        });
      }
    } catch {}

    const synthPresets = {
      synth: {
        label: "Night Synth",
        tempoMs: 2400,
        wave: "triangle",
        cutoff: 1100,
        chords: [
          [220.0, 261.63, 329.63, 392.0],
          [174.61, 220.0, 261.63, 329.63],
          [130.81, 196.0, 246.94, 293.66],
          [196.0, 246.94, 293.66, 392.0],
        ],
      },
      pulse: {
        label: "Cyber Pulse",
        tempoMs: 650,
        wave: "sawtooth",
        cutoff: 750,
        chords: [
          [110.0, 220.0],
          [110.0, 261.63],
          [130.81, 261.63],
          [146.83, 293.66],
        ],
      },
      void: {
        label: "Deep Void",
        tempoMs: 3200,
        wave: "sine",
        cutoff: 620,
        chords: [
          [98.0, 146.83, 220.0],
          [87.31, 130.81, 196.0],
          [73.42, 110.0, 164.81],
          [82.41, 123.47, 196.0],
        ],
      },
    };

    function parseYoutubeId(input) {
      if (!input) return "";
      const s = String(input).trim();
      const m = s.match(/(?:v=|youtu\.be\/|embed\/|shorts\/)([A-Za-z0-9_-]{11})/);
      if (m) return m[1];
      if (/^[A-Za-z0-9_-]{11}$/.test(s)) return s;
      return "";
    }

    function applyVolumeToAll(v) {
      const clamped = Math.max(0, Math.min(1, parseFloat(v) || 0));
      htmlAudio.volume = clamped;
      if (ytPlayer && ytReady && typeof ytPlayer.setVolume === "function") {
        try {
          ytPlayer.setVolume(Math.round(clamped * 100));
        } catch {}
      }
    }

    const prevYtReady = window.onYouTubeIframeAPIReady;
    window.onYouTubeIframeAPIReady = () => {
      if (typeof prevYtReady === "function") {
        try { prevYtReady(); } catch {}
      }
      if (typeof pendingYtAction === "function") {
        const fn = pendingYtAction;
        pendingYtAction = null;
        fn();
      }
    };

    function ensureYoutubePlayer(videoId, onReadyCallback = null) {
      if (onReadyCallback) {
        pendingYtAction = onReadyCallback;
      }
      if (!window.YT || typeof window.YT.Player !== "function") {
        return false;
      }
      if (!ytPlayer && getEl("ytPlayerHost")) {
        ytPlayer = new window.YT.Player("ytPlayerHost", {
          height: "1",
          width: "1",
          videoId,
          playerVars: {
            autoplay: 1,
            loop: loopSingleTrack ? 1 : 0,
            playlist: videoId,
            controls: 0,
          },
          events: {
            onReady: (ev) => {
              ytReady = true;
              try {
                ev.target.setVolume(Math.round((parseFloat(htmlAudio.volume) || 0.45) * 100));
              } catch {}
              if (typeof pendingYtAction === "function") {
                const fn = pendingYtAction;
                pendingYtAction = null;
                fn();
              }
            },
            onStateChange: (ev) => {
              if (!window.YT || !window.YT.PlayerState) return;
              if (ev.data === window.YT.PlayerState.ENDED && loopSingleTrack) {
                ev.target.seekTo(0);
                ev.target.playVideo();
              } else if (ev.data === window.YT.PlayerState.PLAYING) {
                isPlaying = true;
                needsGestureToResume = false;
                activeKind = "youtube";
                syncButtonStates();
              } else if (ev.data === window.YT.PlayerState.PAUSED) {
                if (activeKind === "youtube") {
                  isPlaying = false;
                  syncButtonStates();
                }
              }
            },
          },
        });
      }
      return true;
    }

    function loadSavedTracks() {
      try {
        const raw = readPersisted(STORAGE_KEY_PLAYLIST, "[]");
        const parsed = raw ? JSON.parse(raw) : [];
        return Array.isArray(parsed) ? parsed : [];
      } catch {
        return [];
      }
    }

    function saveTracks(list) {
      writePersisted(STORAGE_KEY_PLAYLIST, JSON.stringify(list));
    }

    function persistFeaturedMap() {
      const mapObj = {};
      Object.entries(featuredTracks).forEach(([k, v]) => {
        if (v.youtubeId) mapObj[k] = v.youtubeId;
      });
      writePersisted(STORAGE_KEY_FEATURED_MAP, JSON.stringify(mapObj));
    }

    function syncLoopUI() {
      htmlAudio.loop = loopSingleTrack;
      writePersisted(STORAGE_KEY_LOOP, String(loopSingleTrack));
      loopBtns.forEach((btn) => {
        btn.textContent = loopSingleTrack ? "↻ Loop: ON" : "↻ Loop: OFF";
        btn.classList.toggle("playing", loopSingleTrack);
      });
    }

    function syncButtonStates() {
      playBtns.forEach((btn) => {
        btn.textContent = isPlaying ? "❚❚ Pause" : "▶ Play";
        btn.classList.toggle("playing", isPlaying);
      });
    }

    function getActiveTrackId() {
      return (trackSelects[0] && trackSelects[0].value) || readPersisted(STORAGE_KEY_TRACK, "freaks") || "freaks";
    }

    function setActiveTrackId(id) {
      const existsInFirst = trackSelects[0]
        ? Array.from(trackSelects[0].options).some((o) => o.value === id)
        : true;
      const finalId = existsInFirst ? id : "freaks";
      trackSelects.forEach((sel) => {
        sel.value = finalId;
      });
      writePersisted(STORAGE_KEY_TRACK, finalId);
      return finalId;
    }

    function rebuildTrackOptions(preferredId = null) {
      const targetId = preferredId || getActiveTrackId();
      const savedTracks = loadSavedTracks();

      trackSelects.forEach((sel) => {
        sel.innerHTML = "";

        Object.entries(featuredTracks).forEach(([key, ft]) => {
          const opt = document.createElement("option");
          opt.value = key;
          opt.textContent = ft.youtubeId ? `★ ${ft.label}` : `★ ${ft.label} (+ link)`;
          sel.appendChild(opt);
        });

        savedTracks.forEach((t) => {
          const opt = document.createElement("option");
          opt.value = t.id;
          opt.textContent = t.youtubeId ? `▶ ${t.name} (YT)` : `♪ ${t.name}`;
          sel.appendChild(opt);
        });

        localFileTracks.forEach((entry, id) => {
          const opt = document.createElement("option");
          opt.value = id;
          opt.textContent = `📁 ${entry.name} (chỉ phiên này)`;
          sel.appendChild(opt);
        });

        Object.entries(synthPresets).forEach(([key, p]) => {
          const opt = document.createElement("option");
          opt.value = key;
          opt.textContent = p.label;
          sel.appendChild(opt);
        });
      });

      setActiveTrackId(targetId);
    }

    function setAudioStatus(text) {
      if (customAudioStatus) customAudioStatus.textContent = text;
    }

    function stopVibe() {
      if (seqTimer) {
        clearInterval(seqTimer);
        seqTimer = null;
      }
      htmlAudio.pause();
      if (ytPlayer && typeof ytPlayer.pauseVideo === "function") {
        try {
          ytPlayer.pauseVideo();
        } catch {}
      }
      isPlaying = false;
      activeKind = null;
      syncButtonStates();
    }

    function playTone(freq, durSec, preset) {
      if (!audioCtx) return;
      const now = audioCtx.currentTime;
      const osc = audioCtx.createOscillator();
      const filter = audioCtx.createBiquadFilter();
      const gain = audioCtx.createGain();

      const vol = parseFloat(htmlAudio.volume) || 0;
      const peak = Math.max(0.0001, vol * 0.14);

      osc.type = preset.wave;
      osc.frequency.setValueAtTime(freq, now);

      filter.type = "lowpass";
      filter.frequency.setValueAtTime(preset.cutoff, now);

      gain.gain.setValueAtTime(0.0001, now);
      gain.gain.linearRampToValueAtTime(peak, now + 0.16);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + durSec);

      osc.connect(filter);
      filter.connect(gain);
      gain.connect(audioCtx.destination);

      osc.start(now);
      osc.stop(now + durSec + 0.05);
    }

    function resolveSelectedSource(id) {
      if (featuredTracks[id]) {
        const ft = featuredTracks[id];
        if (ft.youtubeId) {
          return { kind: "youtube", videoId: ft.youtubeId, title: ft.label };
        }
        return { kind: "missing_source", title: ft.label };
      }
      if (localFileTracks.has(id)) {
        const entry = localFileTracks.get(id);
        return { kind: "audio", src: entry.url, title: entry.name };
      }
      const saved = loadSavedTracks().find((t) => t.id === id);
      if (saved) {
        if (saved.youtubeId) {
          return { kind: "youtube", videoId: saved.youtubeId, title: saved.name };
        }
        if (saved.url) {
          return { kind: "audio", src: saved.url, title: saved.name };
        }
      }
      if (synthPresets[id]) {
        return { kind: "synth", preset: synthPresets[id], title: synthPresets[id].label };
      }
      return { kind: "synth", preset: synthPresets.synth, title: synthPresets.synth.label };
    }

    async function playSelectedVibe({ quiet = false } = {}) {
      if (seqTimer) {
        clearInterval(seqTimer);
        seqTimer = null;
      }

      const chosen = resolveSelectedSource(getActiveTrackId());
      htmlAudio.loop = loopSingleTrack;
      applyVolumeToAll(htmlAudio.volume);

      if (chosen.kind === "missing_source") {
        stopVibe();
        if (customTrackName && !customTrackName.value.trim()) {
          customTrackName.value = chosen.title;
        }
        setAudioStatus(`"${chosen.title}" chưa lưu link — dán link YouTube/nhạc rồi bấm "+ Lưu bài" (chỉ cần làm 1 lần, F5 sẽ tự nhớ).`);
        if (!quiet && chatMusicDrawer) {
          chatMusicDrawer.classList.remove("hidden");
          customUrlInput?.focus();
        }
        return;
      }

      if (chosen.kind === "youtube") {
        htmlAudio.pause();
        const startYt = () => {
          if (!ytPlayer || !ytReady || typeof ytPlayer.loadVideoById !== "function") return;
          try {
            ytPlayer.setVolume(Math.round((parseFloat(htmlAudio.volume) || 0.45) * 100));
            ytPlayer.loadVideoById({ videoId: chosen.videoId, startSeconds: 0 });
            ytPlayer.playVideo();
            isPlaying = true;
            activeKind = "youtube";
            syncButtonStates();
            setAudioStatus(`Đã lưu & đang phát (${loopSingleTrack ? "Loop 1 bài" : "1 lần"}): ${chosen.title}`);
          } catch {}
        };

        if (ytPlayer && ytReady) {
          startYt();
        } else {
          ensureYoutubePlayer(chosen.videoId, startYt);
          needsGestureToResume = true;
          setAudioStatus(`Đã nhớ bài "${chosen.title}" sau F5 — bấm Play hoặc chạm trang để phát.`);
        }
        return;
      }

      if (ytPlayer && typeof ytPlayer.pauseVideo === "function") {
        try {
          ytPlayer.pauseVideo();
        } catch {}
      }

      if (chosen.kind === "audio") {
        if (htmlAudio.src !== chosen.src) {
          htmlAudio.src = chosen.src;
        }
        try {
          await htmlAudio.play();
          isPlaying = true;
          needsGestureToResume = false;
          activeKind = "audio";
          syncButtonStates();
          setAudioStatus(`Đang phát (${loopSingleTrack ? "Loop 1 bài" : "1 lần"}): ${chosen.title}`);
        } catch {
          needsGestureToResume = true;
          setAudioStatus(`Đã nhớ "${chosen.title}" sau F5 — bấm Play hoặc chạm trang để tiếp tục phát.`);
        }
        return;
      }

      htmlAudio.pause();
      const preset = chosen.preset;
      try {
        const AudioContextCtor = window.AudioContext || window.webkitAudioContext;
        if (!AudioContextCtor) return;
        if (!audioCtx) audioCtx = new AudioContextCtor();
        if (audioCtx.state === "suspended") await audioCtx.resume();

        let step = 0;
        const runStep = () => {
          const chord = preset.chords[step % preset.chords.length];
          chord.forEach((f) => playTone(f, (preset.tempoMs / 1000) * 0.95, preset));
          step++;
        };
        runStep();
        seqTimer = setInterval(runStep, preset.tempoMs);
        isPlaying = true;
        needsGestureToResume = false;
        activeKind = "synth";
        syncButtonStates();
        setAudioStatus(`Đang phát (${loopSingleTrack ? "Loop" : "Chạy"}): ${chosen.title}`);
      } catch {}
    }

    toggleMusicPickerBtn?.addEventListener("click", () => {
      chatMusicDrawer?.classList.toggle("hidden");
    });

    rebuildTrackOptions(savedSelectedId);
    syncLoopUI();
    applyVolumeToAll(savedVol);

    const initialSource = resolveSelectedSource(getActiveTrackId());
    if (initialSource.kind === "youtube") {
      setAudioStatus(`Đã giữ link sau F5: ${initialSource.title} (bấm Play để phát)`);
      needsGestureToResume = true;
    } else if (initialSource.kind === "audio") {
      setAudioStatus(`Đã giữ link sau F5: ${initialSource.title} (bấm Play để phát)`);
      htmlAudio.src = initialSource.src;
      needsGestureToResume = true;
    } else {
      setAudioStatus(`Sẵn sàng: ${initialSource.title}`);
    }
    syncButtonStates();

    const unlockResumeHandler = async () => {
      if (!needsGestureToResume) return;
      needsGestureToResume = false;
      await playSelectedVibe({ quiet: true });
    };
    window.addEventListener("pointerdown", unlockResumeHandler, { once: true, passive: true });
    window.addEventListener("keydown", unlockResumeHandler, { once: true, passive: true });

    loopBtns.forEach((btn) => {
      btn.addEventListener("click", () => {
        loopSingleTrack = !loopSingleTrack;
        syncLoopUI();
        if (activeKind === "youtube" && ytPlayer && typeof ytPlayer.setLoop === "function") {
          try {
            ytPlayer.setLoop(loopSingleTrack);
          } catch {}
        }
        if (isPlaying) {
          setAudioStatus(`Đang phát (${loopSingleTrack ? "Loop 1 bài" : "1 lần"}): ${resolveSelectedSource(getActiveTrackId()).title}`);
        }
      });
    });

    playBtns.forEach((btn) => {
      btn.addEventListener("click", async () => {
        needsGestureToResume = false;
        if (isPlaying) {
          stopVibe();
        } else {
          await playSelectedVibe({ quiet: false });
        }
      });
    });

    trackSelects.forEach((sel) => {
      sel.addEventListener("change", async () => {
        const id = setActiveTrackId(sel.value);
        const src = resolveSelectedSource(id);
        if (src.kind === "missing_source") {
          stopVibe();
          if (customTrackName) customTrackName.value = src.title;
          setAudioStatus(`"${src.title}" chưa lưu link — dán link YouTube/nhạc rồi bấm "+ Lưu bài".`);
          return;
        }
        await playSelectedVibe({ quiet: true });
      });
    });

    volRanges.forEach((r) => {
      r.addEventListener("input", () => {
        const v = parseFloat(r.value) || 0;
        applyVolumeToAll(v);
        writePersisted(STORAGE_KEY_VOL, String(v));
        volRanges.forEach((other) => {
          if (other !== r) other.value = r.value;
        });
      });
    });

    saveCustomTrackBtn?.addEventListener("click", async () => {
      const rawUrl = (customUrlInput?.value || "").trim();
      if (!rawUrl) {
        setAudioStatus("Hãy dán link YouTube hoặc link file nhạc (.mp3/.ogg/.wav) rồi bấm + Lưu bài.");
        customUrlInput?.focus();
        return;
      }
      const ytId = parseYoutubeId(rawUrl);
      const typedName = (customTrackName?.value || "").trim();
      const fallbackName = ytId
        ? `YouTube (${ytId})`
        : rawUrl.split("/").pop()?.split("?")[0] || "Bài nhạc riêng";
      const name = typedName || fallbackName;

      const matchedKey = Object.keys(featuredTracks).find(
        (k) => featuredTracks[k].label.toLowerCase() === name.toLowerCase()
      );

      if (matchedKey && ytId) {
        featuredTracks[matchedKey].youtubeId = ytId;
        persistFeaturedMap();
        if (customTrackName) customTrackName.value = "";
        if (customUrlInput) customUrlInput.value = "";
        rebuildTrackOptions(matchedKey);
        await playSelectedVibe({ quiet: true });
        return;
      }

      const newId = `track_${Date.now()}`;
      const list = loadSavedTracks();
      list.push({
        id: newId,
        name,
        url: ytId ? "" : rawUrl,
        youtubeId: ytId || "",
      });
      saveTracks(list);

      if (customTrackName) customTrackName.value = "";
      if (customUrlInput) customUrlInput.value = "";

      rebuildTrackOptions(newId);
      await playSelectedVibe({ quiet: true });
    });

    customFileInput?.addEventListener("change", async () => {
      const files = Array.from(customFileInput.files || []);
      if (files.length === 0) return;

      let lastId = null;
      files.forEach((file, idx) => {
        const id = `file_${Date.now()}_${idx}`;
        const blobUrl = URL.createObjectURL(file);
        localFileTracks.set(id, { name: file.name, url: blobUrl });
        lastId = id;
      });

      if (lastId) {
        rebuildTrackOptions(lastId);
        await playSelectedVibe({ quiet: true });
      }
    });
  })();