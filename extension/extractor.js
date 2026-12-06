/*
 * Playlist Analyzer browser extension extractor and metadata matcher.
 *
 * Works in Chrome/Edge content scripts & popup (attaches window.PlaylistExtractor)
 * and under Node (`require("./extension/extractor.js")`) for automated tests.
 */
(function (root) {
  "use strict";

  var DURATION_RE = /^(\d{1,2}):(\d{2})(?::(\d{2}))?$/;
  var OPEN_KEY_RE = /^0?(1[0-2]|[1-9])\s*([mMdD])$/;
  var PAREN_NOISE_RE = /\s*[\(\[](?:feat\.?|ft\.?|remaster(?:ed)?|radio edit|extended mix|original mix|clean|explicit|deluxe|bonus track)[^\)\]]*[\)\]]/gi;
  var FEAT_RE = /\s+(?:feat\.?|ft\.?|featuring)\s+.*$/i;
  var NON_ALNUM_RE = /[^a-z0-9]+/g;

  function detectPlatform(url) {
    var href = String(url || "");
    if (/^https?:\/\/(?:open|play)\.spotify\.com\/(?:user\/[^/]+\/)?playlist\//i.test(href)) {
      return "spotify";
    }
    if (/^https?:\/\/music\.youtube\.com\/playlist/i.test(href)) {
      return "youtube_music";
    }
    return null;
  }

  function parseDurationText(text) {
    var trimmed = String(text || "").trim();
    var m = DURATION_RE.exec(trimmed);
    if (!m) return null;
    if (m[3] !== undefined) {
      return parseInt(m[1], 10) * 3600 + parseInt(m[2], 10) * 60 + parseInt(m[3], 10);
    }
    return parseInt(m[1], 10) * 60 + parseInt(m[2], 10);
  }

  function formatDuration(seconds) {
    if (seconds === null || seconds === undefined || isNaN(seconds)) return "";
    var s = Math.max(0, Math.round(seconds));
    var h = Math.floor(s / 3600);
    var m = Math.floor((s % 3600) / 60);
    var rem = s % 60;
    if (h > 0) return h + ":" + (m < 10 ? "0" : "") + m + ":" + (rem < 10 ? "0" : "") + rem;
    return m + ":" + (rem < 10 ? "0" : "") + rem;
  }

  function textOf(el) {
    return el && el.textContent ? String(el.textContent).trim() : "";
  }

  function queryAll(parent, selector) {
    if (!parent || typeof parent.querySelectorAll !== "function") return [];
    return Array.prototype.slice.call(parent.querySelectorAll(selector));
  }

  function queryOne(parent, selector) {
    if (!parent || typeof parent.querySelector !== "function") return null;
    return parent.querySelector(selector);
  }

  function findDurationInRow(row) {
    var candidates = queryAll(row, '[data-testid="duration"], [aria-colindex="5"], .fixed-columns yt-formatted-string, span, div, yt-formatted-string');
    for (var i = candidates.length - 1; i >= 0; i--) {
      var txt = textOf(candidates[i]);
      if (DURATION_RE.test(txt)) {
        return { text: txt, seconds: parseDurationText(txt) };
      }
    }
    return { text: "", seconds: null };
  }

  function extractSpotifyTracks(doc) {
    var titleEl = queryOne(doc, '[data-testid="entityTitle"] h1') || queryOne(doc, "h1");
    var playlistName = textOf(titleEl) || "Spotify Playlist";

    var rows = queryAll(doc, '[data-testid="playlist-tracklist"] [data-testid="tracklist-row"]');
    if (!rows.length) {
      rows = queryAll(doc, '[data-testid="tracklist-row"]');
    }

    var tracks = [];
    var seen = {};
    for (var i = 0; i < rows.length; i++) {
      var row = rows[i];
      var trackLink = queryOne(row, 'a[data-testid="internal-track-link"]') || queryOne(row, 'a[href*="/track/"]');
      var title = textOf(trackLink);
      if (!title) {
        var dirEl = queryOne(row, '[aria-colindex="2"] [dir="auto"]') || queryOne(row, '[dir="auto"]');
        title = textOf(dirEl);
      }
      if (!title) continue;

      var artistEls = queryAll(row, 'a[href*="/artist/"]');
      var artistNames = [];
      for (var a = 0; a < artistEls.length; a++) {
        var name = textOf(artistEls[a]);
        if (name && artistNames.indexOf(name) < 0) artistNames.push(name);
      }
      var artist = artistNames.join(", ");

      var href = trackLink && typeof trackLink.getAttribute === "function" ? (trackLink.getAttribute("href") || "") : "";
      var idMatch = /\/track\/([A-Za-z0-9]+)/.exec(href);
      var trackId = idMatch ? idMatch[1] : null;

      var dur = findDurationInRow(row);
      var dedupeKey = trackId || (artist.toLowerCase() + "::" + title.toLowerCase());
      if (seen[dedupeKey]) continue;
      seen[dedupeKey] = true;

      tracks.push({
        position: tracks.length + 1,
        title: title,
        artist: artist,
        duration: dur.seconds,
        durationText: dur.text || formatDuration(dur.seconds),
        trackId: trackId,
        key: "",
        bpm: "",
        energy: ""
      });
    }

    return {
      platform: "spotify",
      playlistName: playlistName,
      tracks: tracks
    };
  }

  function extractYouTubeMusicTracks(doc) {
    var titleEl =
      queryOne(doc, "ytmusic-responsive-header-renderer h1") ||
      queryOne(doc, "ytmusic-detail-header-renderer h2") ||
      queryOne(doc, "h1.title") ||
      queryOne(doc, "h1");
    var playlistName = textOf(titleEl) || "YouTube Music Playlist";

    var rows = queryAll(doc, "ytmusic-playlist-shelf-renderer ytmusic-responsive-list-item-renderer");
    if (!rows.length) {
      rows = queryAll(doc, "ytmusic-responsive-list-item-renderer");
    }

    var tracks = [];
    var seen = {};
    for (var i = 0; i < rows.length; i++) {
      var row = rows[i];
      var titleNode =
        queryOne(row, ".title-column a") ||
        queryOne(row, ".title.ytmusic-responsive-list-item-renderer a") ||
        queryOne(row, ".title-column yt-formatted-string") ||
        queryOne(row, ".title");
      var title = textOf(titleNode);
      if (!title) continue;

      var artistLinks = queryAll(row, '.secondary-flex-columns a[href*="channel/"]');
      var artistNames = [];
      for (var a = 0; a < artistLinks.length; a++) {
        var aname = textOf(artistLinks[a]);
        if (aname && artistNames.indexOf(aname) < 0) artistNames.push(aname);
      }
      if (!artistNames.length) {
        var secCols = queryAll(row, ".secondary-flex-columns yt-formatted-string");
        for (var s = 0; s < secCols.length; s++) {
          var stxt = textOf(secCols[s]);
          if (stxt && !DURATION_RE.test(stxt)) {
            artistNames.push(stxt);
            break;
          }
        }
      }
      var artist = artistNames.join(", ");

      var href = titleNode && typeof titleNode.getAttribute === "function" ? (titleNode.getAttribute("href") || "") : "";
      var idMatch = /[?&]v=([A-Za-z0-9_-]+)/.exec(href);
      var trackId = idMatch ? idMatch[1] : null;

      var dur = findDurationInRow(row);
      var dedupeKey = trackId || (artist.toLowerCase() + "::" + title.toLowerCase());
      if (seen[dedupeKey]) continue;
      seen[dedupeKey] = true;

      tracks.push({
        position: tracks.length + 1,
        title: title,
        artist: artist,
        duration: dur.seconds,
        durationText: dur.text || formatDuration(dur.seconds),
        trackId: trackId,
        key: "",
        bpm: "",
        energy: ""
      });
    }

    return {
      platform: "youtube_music",
      playlistName: playlistName,
      tracks: tracks
    };
  }

  function extractFromDocument(doc, url) {
    var platform = detectPlatform(url);
    if (platform === "spotify") return extractSpotifyTracks(doc);
    if (platform === "youtube_music") return extractYouTubeMusicTracks(doc);
    return { platform: null, playlistName: "", tracks: [] };
  }

  // ------------------------------------------------ Rekordbox & metadata

  function unescapeXml(str) {
    return String(str || "")
      .replace(/&quot;/g, '"')
      .replace(/&apos;/g, "'")
      .replace(/&lt;/g, "<")
      .replace(/&gt;/g, ">")
      .replace(/&amp;/g, "&");
  }

  function normalizeDjKey(raw) {
    var text = String(raw || "").trim();
    if (!text) return "";
    var m = OPEN_KEY_RE.exec(text);
    if (m) {
      var num = parseInt(m[1], 10);
      var camelotNum = ((num + 6) % 12) + 1;
      return camelotNum + (m[2].toLowerCase() === "m" ? "A" : "B");
    }
    return text;
  }

  function estimateEnergyJs(comment, rating, bpm) {
    if (comment) {
      var patterns = [
        /\benergy\s*[:=\-]?\s*(\d+(?:\.\d+)?)(?:\s*\/\s*(10|100))?/i,
        /(?:^|[\s|,;\[\(])E(\d(?:\.\d+)?|10)(?:$|[\s|,;\]\)])/,
        /\b(\d+(?:\.\d+)?)\s*\/\s*10\b/
      ];
      for (var i = 0; i < patterns.length; i++) {
        var m = patterns[i].exec(comment);
        if (m) {
          var val = parseFloat(m[1]);
          if (m[2] === "100" || (val > 10 && val <= 100)) val = val / 10;
          if (val >= 0 && val <= 10) return Math.round(val * 100) / 100;
        }
      }
    }
    if (rating !== null && rating !== undefined && rating > 0) {
      var stars = rating > 5 ? rating / 51 : rating;
      stars = Math.min(5, Math.max(0.5, stars));
      return Math.round(Math.min(10, Math.max(1, stars * 2)) * 100) / 100;
    }
    if (bpm !== null && bpm !== undefined && bpm >= 20 && bpm <= 300) {
      var est = 2.0 + (bpm - 70.0) * (7.0 / 80.0);
      return Math.round(Math.min(10, Math.max(1, est)) * 10) / 10;
    }
    return 5;
  }

  function parseRekordboxXmlTracks(xmlText) {
    var out = [];
    var collectionMatch = /<COLLECTION\b[^>]*>([\s\S]*?)<\/COLLECTION>/i.exec(xmlText);
    var scope = collectionMatch ? collectionMatch[1] : xmlText;
    var trackRe = /<TRACK\b([^>]*?)\/?>/gi;
    var attrRe = /([A-Za-z0-9_:-]+)\s*=\s*"([^"]*)"/g;
    var m;
    while ((m = trackRe.exec(scope)) !== null) {
      var attrs = {};
      var am;
      attrRe.lastIndex = 0;
      while ((am = attrRe.exec(m[1])) !== null) {
        attrs[am[1]] = unescapeXml(am[2]);
      }
      if (!attrs.Name) continue;
      var bpm = attrs.AverageBpm ? parseFloat(attrs.AverageBpm.replace(",", ".")) : null;
      if (bpm !== null && isNaN(bpm)) bpm = null;
      var rating = attrs.Rating ? parseFloat(attrs.Rating) : null;
      if (rating !== null && isNaN(rating)) rating = null;
      var duration = attrs.TotalTime ? parseFloat(attrs.TotalTime) : null;
      if (duration !== null && isNaN(duration)) duration = null;
      var key = normalizeDjKey(attrs.Tonality || "");
      var energy = estimateEnergyJs(attrs.Comments || "", rating, bpm);
      out.push({
        title: attrs.Name.trim(),
        artist: (attrs.Artist || "").trim(),
        key: key,
        bpm: bpm,
        energy: energy,
        duration: duration,
        genre: attrs.Genre ? attrs.Genre.trim() : null
      });
    }
    return out;
  }

  function parseMetadataFile(text, filename, engine) {
    var cleaned = String(text || "").replace(/^\uFEFF/, "").trim();
    var lower = String(filename || "").toLowerCase();
    if (lower.slice(-4) === ".xml" || cleaned.indexOf("<DJ_PLAYLISTS") >= 0) {
      return parseRekordboxXmlTracks(cleaned);
    }
    if (!engine || typeof engine.parse !== "function") {
      throw new Error("PlaylistAnalyzer engine is required to parse CSV/JSON metadata");
    }
    var parsed = engine.parse(cleaned, "auto", "Metadata", true);
    return parsed.tracks.map(function (t) {
      return {
        title: t.title,
        artist: t.artist,
        key: t.key.code,
        bpm: t.bpm,
        energy: t.energy,
        duration: t.duration,
        genre: t.genre
      };
    });
  }

  function normalizeTextToken(text) {
    return String(text || "")
      .replace(PAREN_NOISE_RE, "")
      .replace(FEAT_RE, "")
      .toLowerCase()
      .replace(NON_ALNUM_RE, " ")
      .trim();
  }

  function normalizeTrackKey(artist, title) {
    var primary = String(artist || "").split(",")[0];
    return normalizeTextToken(primary) + "::" + normalizeTextToken(title);
  }

  function mergeMetadata(scrapedTracks, metadataEntries) {
    var byFull = {};
    var byPrimary = {};
    var byTitle = {};
    for (var i = 0; i < metadataEntries.length; i++) {
      var entry = metadataEntries[i];
      var fullKey = normalizeTextToken(entry.artist) + "::" + normalizeTextToken(entry.title);
      var primKey = normalizeTrackKey(entry.artist, entry.title);
      var titleKey = normalizeTextToken(entry.title);
      if (!byFull[fullKey]) byFull[fullKey] = entry;
      if (!byPrimary[primKey]) byPrimary[primKey] = entry;
      if (!(titleKey in byTitle)) byTitle[titleKey] = entry;
      else if (byTitle[titleKey] !== entry) byTitle[titleKey] = null;
    }

    var matchedCount = 0;
    var merged = scrapedTracks.map(function (track) {
      var fullKey = normalizeTextToken(track.artist) + "::" + normalizeTextToken(track.title);
      var primKey = normalizeTrackKey(track.artist, track.title);
      var titleKey = normalizeTextToken(track.title);
      var hit = byFull[fullKey] || byPrimary[primKey] || byTitle[titleKey] || null;
      if (!hit) return Object.assign({}, track);
      matchedCount += 1;
      return Object.assign({}, track, {
        key: hit.key || track.key,
        bpm: hit.bpm !== null && hit.bpm !== undefined ? hit.bpm : track.bpm,
        energy: hit.energy !== null && hit.energy !== undefined ? hit.energy : track.energy,
        genre: hit.genre || track.genre || null
      });
    });

    return {
      tracks: merged,
      matchedCount: matchedCount,
      unmatchedCount: merged.length - matchedCount
    };
  }

  function analyzeTracks(tracks, playlistName, engine, sourceFormat) {
    if (!engine || typeof engine.parse !== "function" || typeof engine.analyze !== "function") {
      throw new Error("PlaylistAnalyzer engine is not loaded");
    }
    var payloadTracks = tracks.map(function (t) {
      return {
        title: t.title,
        artist: t.artist,
        key: normalizeDjKey(t.key),
        bpm: t.bpm,
        energy: t.energy !== "" && t.energy !== null && t.energy !== undefined ? t.energy : 5,
        duration: t.duration !== null && t.duration !== undefined ? t.duration : null,
        genre: t.genre || null
      };
    });
    var jsonText = JSON.stringify({ name: playlistName || "Web Playlist", tracks: payloadTracks });
    var playlist = engine.parse(jsonText, "json", playlistName || "Web Playlist", true);
    if (sourceFormat) playlist.source_format = sourceFormat;
    return engine.analyze(playlist);
  }

  function buildM3u8FromAnalysis(result) {
    var lines = ["#EXTM3U", "#PLAYLIST:" + (result.playlist.name || "Playlist")];
    var tracks = result.suggested_order ? result.suggested_order.tracks : result.tracks;
    for (var i = 0; i < tracks.length; i++) {
      var t = tracks[i];
      var label = t.artist ? t.artist + " - " + t.title : t.title;
      lines.push("#EXTINF:-1," + label);
      lines.push("#EXTPA:key=" + t.key + ",bpm=" + t.bpm + ",energy=" + t.energy);
      lines.push(label.replace(/[^\w\-. ]+/g, "_") + ".mp3");
    }
    return lines.join("\n") + "\n";
  }

  var API = {
    detectPlatform: detectPlatform,
    parseDurationText: parseDurationText,
    formatDuration: formatDuration,
    extractSpotifyTracks: extractSpotifyTracks,
    extractYouTubeMusicTracks: extractYouTubeMusicTracks,
    extractFromDocument: extractFromDocument,
    parseRekordboxXmlTracks: parseRekordboxXmlTracks,
    parseMetadataFile: parseMetadataFile,
    normalizeTextToken: normalizeTextToken,
    normalizeTrackKey: normalizeTrackKey,
    mergeMetadata: mergeMetadata,
    analyzeTracks: analyzeTracks,
    buildM3u8FromAnalysis: buildM3u8FromAnalysis
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = API;
  }
  root.PlaylistExtractor = API;
})(typeof globalThis !== "undefined" ? globalThis : this);
