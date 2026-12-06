/*
 * Playlist Analyzer Chrome/Edge popup controller.
 * Uses window.PlaylistAnalyzer (synced from docs/app.js) and window.PlaylistExtractor.
 */
(function () {
  "use strict";

  var state = {
    tabId: null,
    platform: null,
    playlistName: "",
    tracks: [],
    lastResult: null
  };

  function $(id) {
    return document.getElementById(id);
  }

  function esc(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function setStatus(text, kind) {
    var el = $("ext-status");
    el.textContent = text;
    el.className = "ext-status" + (kind ? " " + kind : "");
  }

  function storageKey() {
    return "pa_edits::" + (state.platform || "web") + "::" + (state.playlistName || "default");
  }

  function saveEdits() {
    if (typeof chrome === "undefined" || !chrome.storage || !chrome.storage.local) return;
    var map = {};
    state.tracks.forEach(function (t) {
      var id = window.PlaylistExtractor.normalizeTrackKey(t.artist, t.title);
      map[id] = { key: t.key, bpm: t.bpm, energy: t.energy };
    });
    var obj = {};
    obj[storageKey()] = map;
    chrome.storage.local.set(obj);
  }

  function loadSavedEdits(callback) {
    if (typeof chrome === "undefined" || !chrome.storage || !chrome.storage.local) {
      callback();
      return;
    }
    var key = storageKey();
    chrome.storage.local.get([key], function (res) {
      var saved = res && res[key];
      if (saved) {
        state.tracks.forEach(function (t) {
          var id = window.PlaylistExtractor.normalizeTrackKey(t.artist, t.title);
          if (saved[id]) {
            if (saved[id].key && !t.key) t.key = saved[id].key;
            if (saved[id].bpm !== "" && saved[id].bpm != null && !t.bpm) t.bpm = saved[id].bpm;
            if (saved[id].energy !== "" && saved[id].energy != null && !t.energy) t.energy = saved[id].energy;
          }
        });
      }
      callback();
    });
  }

  function renderTracksTable() {
    var tbody = $("ext-tracks-body");
    $("ext-track-count").textContent = state.tracks.length + " track(s)";
    $("ext-analyze").disabled = state.tracks.length === 0;
    tbody.innerHTML = state.tracks
      .map(function (t, idx) {
        return (
          '<tr data-idx="' + idx + '">' +
          '<td class="ext-muted">' + (idx + 1) + "</td>" +
          '<td><span class="ext-track-title">' + esc(t.title) + '</span><span class="ext-track-artist">' + esc(t.artist) + "</span></td>" +
          '<td><input class="ext-input" data-field="key" value="' + esc(t.key) + '" placeholder="8A / Am"></td>' +
          '<td><input class="ext-input" data-field="bpm" value="' + esc(t.bpm) + '" placeholder="124"></td>' +
          '<td><input class="ext-input ext-input-energy" data-field="energy" value="' + esc(t.energy) + '" placeholder="5"></td>' +
          "</tr>"
        );
      })
      .join("");
  }

  function renderAnalysis(result) {
    var so = result.suggested_order;
    var cats = result.transition_summary.categories;
    var summary = $("ext-summary");
    summary.hidden = false;
    summary.innerHTML =
      '<div class="ext-tile"><p class="ext-tile-label">Flow Score</p><p class="ext-tile-value">' + result.flow_score + '/100</p><p class="ext-tile-note">' +
      cats.compatible + " of " + result.transition_summary.total + " smooth</p></div>" +
      '<div class="ext-tile"><p class="ext-tile-label">Reordered</p><p class="ext-tile-value">' + so.flow_after + '/100</p><p class="ext-tile-note">' +
      (so.kept_original ? "already best" : (so.improvement >= 0 ? "+" : "") + so.improvement + " pts") + "</p></div>" +
      '<div class="ext-tile"><p class="ext-tile-label">Median BPM</p><p class="ext-tile-value">' + result.tempo.median + '</p><p class="ext-tile-note">' +
      result.tempo.min + "-" + result.tempo.max + "</p></div>" +
      '<div class="ext-tile"><p class="ext-tile-label">Energy</p><p class="ext-tile-value">' + esc(result.energy.shape) + '</p><p class="ext-tile-note">mean ' +
      result.energy.mean + "/10</p></div>";

    var resultsSec = $("ext-results");
    resultsSec.hidden = false;
    $("ext-order-note").textContent = so.kept_original
      ? "Current order already scores highest"
      : "Flow " + so.flow_before + " -> " + so.flow_after + " (+" + so.improvement + ")";

    $("ext-order-list").innerHTML = so.tracks
      .map(function (t, i) {
        var nxt = so.transitions[i];
        var tag = nxt
          ? '<span class="ext-badge ext-badge-' + esc(nxt.category) + '">' + esc(nxt.category.replace("_", " ")) + "</span>"
          : '<span class="ext-muted">end</span>';
        return (
          '<li class="ext-order-row">' +
          "<strong>" + t.new_position + "</strong>" +
          '<span class="ext-muted">#' + t.original_position + "</span>" +
          '<div><span class="ext-track-title">' + esc(t.title) + '</span><span class="ext-track-artist">' +
          esc(t.artist) + " &middot; " + esc(t.key) + " &middot; " + esc(t.bpm) + " BPM &middot; E" + esc(t.energy) + "</span></div>" +
          tag +
          "</li>"
        );
      })
      .join("");

    $("ext-show-page").disabled = state.tabId === null;
    $("ext-export-m3u").disabled = false;
  }

  function runAnalysis() {
    var ready = state.tracks.filter(function (t) {
      return String(t.key || "").trim() && String(t.bpm || "").trim();
    });
    if (ready.length < 2) {
      setStatus("Fill in Key and BPM for at least 2 tracks (or load a Rekordbox XML / CSV file).", "error");
      return;
    }
    try {
      var result = window.PlaylistExtractor.analyzeTracks(
        ready,
        state.playlistName,
        window.PlaylistAnalyzer,
        state.platform || "extension"
      );
      state.lastResult = result;
      renderAnalysis(result);
      setStatus(
        "Analyzed " + result.playlist.track_count + " tracks. Flow " + result.flow_score +
        "/100 -> suggested " + result.suggested_order.flow_after + "/100.",
        "ok"
      );
    } catch (err) {
      setStatus(err.message || String(err), "error");
    }
  }

  function scanActiveTab() {
    if (typeof chrome === "undefined" || !chrome.tabs) {
      setStatus("Chrome extension APIs unavailable in standalone view.", "error");
      return;
    }
    chrome.tabs.query({ active: true, currentWindow: true }, function (tabs) {
      var tab = tabs && tabs[0];
      if (!tab) {
        setStatus("No active tab found.", "error");
        return;
      }
      var platform = window.PlaylistExtractor.detectPlatform(tab.url);
      if (!platform) {
        $("ext-playlist-name").textContent = "Unsupported tab";
        $("ext-platform-meta").textContent = "Navigate to open.spotify.com/playlist/... or music.youtube.com/playlist...";
        setStatus("Open a Spotify Web or YouTube Music playlist to scrape tracks.", "error");
        return;
      }
      state.tabId = tab.id;
      state.platform = platform;
      chrome.tabs.sendMessage(tab.id, { type: "SCRAPE_PLAYLIST" }, function (response) {
        if (chrome.runtime.lastError || !response || !response.ok) {
          setStatus("Could not read playlist from tab. Reload the playlist tab and click Rescan.", "error");
          return;
        }
        state.playlistName = response.playlistName || "Web Playlist";
        state.tracks = response.tracks || [];
        $("ext-playlist-name").textContent = state.playlistName;
        $("ext-platform-meta").textContent =
          (platform === "spotify" ? "Spotify Web" : "YouTube Music") +
          " · " + state.tracks.length + " visible tracks scraped";
        loadSavedEdits(function () {
          renderTracksTable();
          var tagged = state.tracks.filter(function (t) { return t.key && t.bpm; }).length;
          if (tagged >= 2) {
            setStatus("Loaded " + state.tracks.length + " tracks (" + tagged + " with saved key/BPM). Ready to analyze.", "ok");
          } else {
            setStatus("Scraped " + state.tracks.length + " tracks. Load a Rekordbox XML / CSV or enter Key & BPM below.", "");
          }
        });
      });
    });
  }

  function initPopup() {
    $("ext-rescan").addEventListener("click", scanActiveTab);
    $("ext-analyze").addEventListener("click", runAnalysis);

    $("ext-tracks-body").addEventListener("input", function (ev) {
      var input = ev.target;
      var field = input.getAttribute("data-field");
      var row = input.closest("tr");
      if (!field || !row) return;
      var idx = parseInt(row.getAttribute("data-idx"), 10);
      if (!isNaN(idx) && state.tracks[idx]) {
        state.tracks[idx][field] = input.value;
        saveEdits();
      }
    });

    $("ext-meta-file").addEventListener("change", function (ev) {
      var file = ev.target.files && ev.target.files[0];
      if (!file) return;
      var reader = new FileReader();
      reader.onload = function () {
        try {
          var entries = window.PlaylistExtractor.parseMetadataFile(
            reader.result,
            file.name,
            window.PlaylistAnalyzer
          );
          var merged = window.PlaylistExtractor.mergeMetadata(state.tracks, entries);
          state.tracks = merged.tracks;
          saveEdits();
          renderTracksTable();
          setStatus(
            "Matched " + merged.matchedCount + " of " + state.tracks.length +
            " tracks from " + file.name + ".",
            merged.matchedCount > 0 ? "ok" : "error"
          );
          if (merged.matchedCount >= 2) runAnalysis();
        } catch (err) {
          setStatus("Could not read metadata file: " + (err.message || err), "error");
        }
      };
      reader.readAsText(file);
    });

    $("ext-show-page").addEventListener("click", function () {
      if (!state.lastResult || state.tabId === null) return;
      chrome.tabs.sendMessage(
        state.tabId,
        {
          type: "SHOW_REORDERED_OVERLAY",
          payload: {
            playlistName: state.playlistName,
            suggested_order: state.lastResult.suggested_order
          }
        },
        function () {
          if (chrome.runtime.lastError) {
            setStatus("Could not display overlay in tab. Reload the tab and try again.", "error");
          } else {
            setStatus("Displayed reordered tracklist inside the active tab.", "ok");
          }
        }
      );
    });

    $("ext-export-m3u").addEventListener("click", function () {
      if (!state.lastResult) return;
      var text = window.PlaylistExtractor.buildM3u8FromAnalysis(state.lastResult);
      var blob = new Blob([text], { type: "audio/x-mpegurl" });
      var a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = (state.playlistName || "playlist").toLowerCase().replace(/[^a-z0-9]+/g, "-") + "-reordered.m3u8";
      document.body.appendChild(a);
      a.click();
      a.remove();
    });

    scanActiveTab();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initPopup);
  } else {
    initPopup();
  }
})();
