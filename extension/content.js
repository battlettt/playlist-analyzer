/*
 * Playlist Analyzer content script for Spotify Web and YouTube Music.
 * Scrapes visible playlist tracks and renders the reordered tracklist overlay.
 */
(function (root) {
  "use strict";

  var OVERLAY_ID = "pa-ext-overlay";

  function esc(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function badgeText(category) {
    if (category === "compatible") return "Compatible";
    if (category === "energy_boost") return "Boost +2";
    if (category === "energy_drop") return "Drop -2";
    return "Clash";
  }

  function removeOverlay(doc) {
    var existing = doc.getElementById(OVERLAY_ID);
    if (existing && typeof existing.remove === "function") {
      existing.remove();
    } else if (existing && existing.parentNode) {
      existing.parentNode.removeChild(existing);
    }
  }

  function renderOverlay(doc, payload) {
    removeOverlay(doc);
    var panel = doc.createElement("aside");
    panel.id = OVERLAY_ID;
    panel.className = "pa-ext-panel";
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-label", "Reordered playlist");

    var so = payload.suggested_order;
    var tracks = so ? so.tracks : [];
    var transitions = so ? so.transitions : [];
    var delta = so ? so.improvement : 0;
    var sign = delta > 0 ? "+" + delta : String(delta);

    var rowsHtml = tracks
      .map(function (t, idx) {
        var next = transitions[idx];
        var nextTag = next
          ? '<span class="pa-ext-badge pa-ext-' + esc(next.category) + '">' + esc(badgeText(next.category)) + "</span>"
          : '<span class="pa-ext-end">End</span>';
        return (
          '<li class="pa-ext-row">' +
          '<span class="pa-ext-pos">' + t.new_position + "</span>" +
          '<span class="pa-ext-was">#' + t.original_position + "</span>" +
          '<span class="pa-ext-track"><strong>' + esc(t.title) + "</strong><span>" + esc(t.artist) + "</span></span>" +
          '<span class="pa-ext-meta">' + esc(t.key) + " &middot; " + esc(t.bpm) + " BPM &middot; E" + esc(t.energy) + "</span>" +
          nextTag +
          "</li>"
        );
      })
      .join("");

    panel.innerHTML =
      '<div class="pa-ext-head">' +
      '<div><p class="pa-ext-eyebrow">Playlist Analyzer</p>' +
      '<h2 class="pa-ext-title">' + esc(payload.playlistName || "Reordered Playlist") + "</h2>" +
      '<p class="pa-ext-score">Flow score <strong>' + esc(so.flow_before) + " &rarr; " + esc(so.flow_after) +
      "</strong> (" + esc(sign) + ")</p></div>" +
      '<div class="pa-ext-actions">' +
      '<button type="button" class="pa-ext-btn" data-pa-action="copy">Copy</button>' +
      '<button type="button" class="pa-ext-btn pa-ext-close" data-pa-action="close" aria-label="Close">&times;</button>' +
      "</div></div>" +
      '<ol class="pa-ext-list">' + rowsHtml + "</ol>";

    if (doc.body && typeof doc.body.appendChild === "function") {
      doc.body.appendChild(panel);
    }

    if (typeof panel.addEventListener === "function") {
      panel.addEventListener("click", function (ev) {
        var target = ev.target;
        var action = target && typeof target.getAttribute === "function" ? target.getAttribute("data-pa-action") : null;
        if (action === "close") {
          removeOverlay(doc);
        } else if (action === "copy") {
          var plain = tracks
            .map(function (t) {
              return t.new_position + ". " + t.artist + " - " + t.title + " [" + t.key + ", " + t.bpm + " BPM, E" + t.energy + "] (was #" + t.original_position + ")";
            })
            .join("\n");
          if (typeof navigator !== "undefined" && navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(plain).catch(function () {});
          }
          target.textContent = "Copied";
        }
      });
    }
    return panel;
  }

  function handleMessage(message, doc, url, extractor) {
    if (!message || !message.type) return { ok: false, error: "missing message type" };
    if (message.type === "SCRAPE_PLAYLIST") {
      var data = extractor.extractFromDocument(doc, url);
      return {
        ok: true,
        platform: data.platform,
        playlistName: data.playlistName,
        tracks: data.tracks
      };
    }
    if (message.type === "SHOW_REORDERED_OVERLAY") {
      renderOverlay(doc, message.payload || {});
      return { ok: true, visible: true };
    }
    if (message.type === "HIDE_REORDERED_OVERLAY") {
      removeOverlay(doc);
      return { ok: true, visible: false };
    }
    return { ok: false, error: "unknown message type: " + message.type };
  }

  if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.onMessage) {
    chrome.runtime.onMessage.addListener(function (message, _sender, sendResponse) {
      var res = handleMessage(
        message,
        document,
        window.location.href,
        root.PlaylistExtractor
      );
      sendResponse(res);
      return false;
    });
  }

  var API = {
    OVERLAY_ID: OVERLAY_ID,
    renderOverlay: renderOverlay,
    removeOverlay: removeOverlay,
    handleMessage: handleMessage
  };
  if (typeof module !== "undefined" && module.exports) {
    module.exports = API;
  }
  root.PlaylistAnalyzerContent = API;
})(typeof globalThis !== "undefined" ? globalThis : this);
