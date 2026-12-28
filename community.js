(function (global) {
  "use strict";

  var SUPABASE_URL = "https://fvzbvcfklwkafnlwfqdz.supabase.co";
  var SUPABASE_PUBLISHABLE_KEY = "sb_publishable_WZO1jGY6pzk2EHVQwxs-fQ_BaZzk2aK";
  var SUPABASE_SDK_URL = "./vendor/supabase-2.49.4.js";
  // Our own copy of the official release. The browser refuses it if it ever differs. Changing the version means changing this too.
  var SUPABASE_SDK_SRI = "sha384-rwykjmWNwVxboyFmvK9OXN0wj9hnMHA2aAHtits54DuACyCq0M2PrSNxhRb+hvXT";
  var PAGE_SIZE = 20;

  var REPORT_REASONS = [
    { key: "offensive_username", label: "Offensive username" },
    { key: "spam", label: "Spam" },
    { key: "impersonation", label: "Impersonation" },
    { key: "harassment", label: "Harassment" },
    { key: "other", label: "Other" }
  ];

  var cstate = {
    client: null,
    sdkPromise: null,
    ready: false,
    session: null,
    profile: null,
    tab: "latest",           // "latest" | "following" | "leaderboard"
    lbPeriod: "week",        // "week" | "all"
    feed: [],
    feedLoading: false,
    feedError: "",
    feedHasMore: false,
    feedCursor: null,        // { created_at, id }
    leaderboard: [],
    lbLoading: false,
    lbError: "",
    followingSet: {},        // user_id -> true
    userFilter: null,        // username string or null
    postGameId: null,        // open post-to-community modal for gameId
    postQuotes: [],
    postSelectedKey: "",
    postLoading: false,
    postSubmitting: false,
    postMessage: "",
    postError: "",
    reportTarget: null,      // { type: "pick"|"profile", id, label }
    reportReason: "offensive_username",
    reportBusy: false,
    reportMsg: "",
    confirmDelete: false,
    deleteBusy: false,
    usernameInput: "",
    usernameError: "",
    usernameBusy: false,
    gameFeeds: {},           // gameId -> { loading, error, items, loaded }
    authError: "",
    demoData: null           // optional local preview/screenshot example data (never written to DB)
  };

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtPrice(p) {
    var n = Number(p);
    if (!isFinite(n)) return "";
    return n > 0 ? "+" + n : String(n);
  }

  function fmtLine(market, side, line) {
    if (market === "moneyline") {
      return side === "DRAW" ? "Draw" : side + " ML";
    }
    var n = Number(line);
    if (!isFinite(n)) return String(side || "");
    if (market === "spread") {
      return side + " " + (n > 0 ? "+" + n : String(n));
    }
    if (market === "total") {
      var lbl = String(side || "").toLowerCase() === "under" ? "Under" : "Over";
      return lbl + " " + n;
    }
    return String(side || "");
  }

  function fmtUnits(u) {
    var n = Number(u);
    if (!isFinite(n)) return "0.00u";
    var sign = n > 0 ? "+" : "";
    return sign + n.toFixed(2) + "u";
  }

  function fmtRelTime(iso) {
    if (!iso) return "";
    var ts = Date.parse(iso);
    if (!isFinite(ts)) return "";
    var diff = Math.max(0, Math.floor((Date.now() - ts) / 1000));
    if (diff < 60) return "just now";
    if (diff < 3600) return Math.floor(diff / 60) + "m ago";
    if (diff < 86400) return Math.floor(diff / 3600) + "h ago";
    return Math.floor(diff / 86400) + "d ago";
  }

  function fmtStatusBadge(status, netUnits) {
    if (status === "won") return '<span class="comm-badge comm-won">Won ' + esc(fmtUnits(netUnits)) + "</span>";
    if (status === "lost") return '<span class="comm-badge comm-lost">Lost ' + esc(fmtUnits(netUnits)) + "</span>";
    if (status === "push") return '<span class="comm-badge comm-push">Push 0.00u</span>';
    if (status === "void") return '<span class="comm-badge comm-push">Void</span>';
    return '<span class="comm-badge comm-pending">Pending</span>';
  }

  function notify(msg) {
    if (global.RussdexCommunityHost && typeof global.RussdexCommunityHost.toast === "function") {
      global.RussdexCommunityHost.toast(msg);
    }
  }

  function loadSdk() {
    if (cstate.client) return Promise.resolve(cstate.client);
    if (cstate.sdkPromise) return cstate.sdkPromise;
    cstate.sdkPromise = new Promise(function (resolve, reject) {
      function initClient() {
        try {
          if (!global.supabase || typeof global.supabase.createClient !== "function") {
            return reject(new Error("Supabase client unavailable"));
          }
          cstate.client = global.supabase.createClient(SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY, {
            auth: {
              persistSession: true,
              autoRefreshToken: true,
              detectSessionInUrl: false,
              flowType: "pkce"
            }
          });
          resolve(cstate.client);
        } catch (e) {
          reject(e);
        }
      }
      if (global.supabase && typeof global.supabase.createClient === "function") {
        initClient();
        return;
      }
      var s = document.createElement("script");
      s.src = SUPABASE_SDK_URL;
      s.async = true;
      s.crossOrigin = "anonymous";
      s.integrity = SUPABASE_SDK_SRI;
      s.onload = initClient;
      s.onerror = function () { reject(new Error("Could not load Supabase client")); };
      document.head.appendChild(s);
    });
    return cstate.sdkPromise;
  }

  var authReturn = global.RussdexCommunityAuthReturn || null;
  var initPromise = null;

  function authErrorHtml() {
    return cstate.authError ? '<p class="comm-err" role="alert">' + esc(cstate.authError) + "</p>" : "";
  }

  function init() {
    if (cstate.ready) return Promise.resolve();
    if (cstate.demoData) {
      cstate.ready = true;
      return Promise.resolve();
    }
    if (initPromise) return initPromise;
    initPromise = loadSdk().then(function (client) {
      client.auth.onAuthStateChange(function (_event, session) {
        cstate.session = session || null;
        var nextUid = cstate.session && cstate.session.user ? cstate.session.user.id : null;
        if (!nextUid || (modState.uid && modState.uid !== nextUid)) resetModeration();
        if (cstate.session && cstate.session.user) {
          refreshProfile().then(function () { renderAll(); });
        } else {
          cstate.profile = null;
          cstate.followingSet = {};
          renderAll();
        }
      });
      var exchange = Promise.resolve();
      if (authReturn && !authReturn.done) {
        if (authReturn.error) {
          cstate.authError = authReturn.error;
        } else if (authReturn.code) {
          var code = authReturn.code;
          authReturn.code = "";
          exchange = Promise.resolve().then(function () {
            return client.auth.exchangeCodeForSession(code);
          }).then(function (res) {
            if (!res || res.error || !res.data || !res.data.session) {
              cstate.authError = "Google sign-in didn't complete. Please try again in the same browser.";
            } else {
              cstate.authError = "";
            }
          }).catch(function () {
            cstate.authError = "Google sign-in didn't complete. Please try again.";
          });
        }
      }
      return exchange.then(function () {
        if (authReturn) authReturn.done = true;
        return client.auth.getSession();
      }).then(function (res) {
        cstate.ready = true;
        cstate.session = (res && res.data && res.data.session) || null;
        if (cstate.session && cstate.session.user) {
          return refreshProfile();
        }
        resetModeration();
      });
    }).then(function () {
      initPromise = null;
      renderAll();
    }, function (e) {
      initPromise = null;
      if (authReturn && !authReturn.done) {
        authReturn.done = true;
        authReturn.code = "";
        cstate.authError = "Google sign-in couldn't be completed because the community service is unavailable. Please try again.";
        renderAll();
      }
      throw e;
    });
    return initPromise;
  }

  function refreshProfile() {
    refreshModeration();
    if (!cstate.client || !cstate.session || !cstate.session.user) {
      cstate.profile = null;
      cstate.followingSet = {};
      return Promise.resolve();
    }
    var uid = cstate.session.user.id;
    return Promise.all([
      cstate.client.from("profiles").select("user_id,username,username_hidden,is_banned,created_at").eq("user_id", uid).maybeSingle(),
      cstate.client.from("follows").select("followed_id").eq("follower_id", uid)
    ]).then(function (results) {
      cstate.profile = (results[0] && results[0].data) || null;
      var fset = {};
      var rows = (results[1] && results[1].data) || [];
      for (var i = 0; i < rows.length; i++) fset[rows[i].followed_id] = true;
      cstate.followingSet = fset;
    }).catch(function () {});
  }

  function signInWithGoogle() {
    cstate.authError = "";
    return init().then(function () {
      if (!cstate.client) return;
      var redirectTo = global.location.origin + global.location.pathname;
      return cstate.client.auth.signInWithOAuth({
        provider: "google",
        options: { redirectTo: redirectTo }
      });
    }).then(function (res) {
      if (res && res.error) {
        cstate.authError = res.error.message || "Google sign-in is not configured yet.";
        renderAll();
      }
    }).catch(function (e) {
      cstate.authError = (e && e.message) || "Could not start Google sign-in.";
      renderAll();
    });
  }

  function signOut() {
    if (!cstate.client) return;
    cstate.client.auth.signOut().then(function () {
      cstate.session = null;
      resetModeration();
      cstate.profile = null;
      cstate.followingSet = {};
      cstate.confirmDelete = false;
      notify("Signed out");
      renderAll();
    });
  }

  function submitUsername(raw) {
    var clean = String(raw || "").trim();
    if (!/^[A-Za-z0-9_]{3,20}$/.test(clean)) {
      cstate.usernameError = "Use 3–20 letters, numbers, or underscores.";
      renderAll();
      return;
    }
    cstate.usernameBusy = true;
    cstate.usernameError = "";
    renderAll();
    init().then(function () {
      return cstate.client.rpc("set_username", { p_username: clean });
    }).then(function (res) {
      cstate.usernameBusy = false;
      if (res.error) {
        cstate.usernameError = humanizeError(res.error.message);
      } else {
        cstate.profile = res.data;
        cstate.usernameInput = "";
        notify("Username saved: @" + res.data.username);
      }
      renderAll();
    }).catch(function (e) {
      cstate.usernameBusy = false;
      cstate.usernameError = humanizeError(e && e.message);
      renderAll();
    });
  }

  function humanizeError(msg) {
    var s = String(msg || "Something went wrong.");
    var idx = s.indexOf(": ");
    if (/^(INVALID_USERNAME|USERNAME_RESERVED|USERNAME_TAKEN|ACCOUNT_BANNED|USERNAME_LOCKED|PROFILE_REQUIRED|INVALID_MARKET|DAILY_CAP_REACHED|GAME_NOT_FOUND|GAME_NOT_SCHEDULED|GAME_STARTED|QUOTE_NOT_FOUND|QUOTE_STALE|ALREADY_PICKED|FORBIDDEN):/.test(s)) {
      return s.slice(idx + 2);
    }
    if (s.indexOf("PRICE_CHANGED|") === 0) {
      var parts = s.split("|");
      return "Line moved to " + (parts[1] ? parts[1] + " " : "") + fmtPrice(parts[2]) + " (" + (parts[3] || "Market") + "). Tap Post again to lock the updated price.";
    }
    return s;
  }

  function loadFeed(reset) {
    if (cstate.demoData) {
      cstate.feedLoading = false;
      cstate.feedError = "";
      var src = cstate.tab === "following" ? (cstate.demoData.following || []) : (cstate.demoData.latest || []);
      if (cstate.userFilter) {
        src = (cstate.demoData.latest || []).filter(function (x) { return x.username.toLowerCase() === cstate.userFilter.toLowerCase(); });
      }
      cstate.feed = src.slice();
      cstate.feedHasMore = false;
      renderAll();
      return Promise.resolve();
    }
    if (cstate.feedLoading) return Promise.resolve();
    if (reset) {
      cstate.feed = [];
      cstate.feedCursor = null;
      cstate.feedHasMore = false;
    }
    cstate.feedLoading = true;
    cstate.feedError = "";
    renderAll();

    return init().then(function () {
      var mode = cstate.userFilter ? "user" : (cstate.tab === "following" ? "following" : "latest");
      if (mode === "following" && !cstate.session) {
        cstate.feedLoading = false;
        cstate.feed = [];
        cstate.feedHasMore = false;
        renderAll();
        return;
      }
      var params = {
        p_mode: mode,
        p_limit: PAGE_SIZE,
        p_before_created_at: cstate.feedCursor ? cstate.feedCursor.created_at : null,
        p_before_id: cstate.feedCursor ? cstate.feedCursor.id : null,
        p_game_id: null,
        p_username: cstate.userFilter || null
      };
      return cstate.client.rpc("get_community_feed", params).then(function (res) {
        cstate.feedLoading = false;
        if (res.error) {
          cstate.feedError = humanizeError(res.error.message);
        } else {
          var rows = res.data || [];
          cstate.feed = reset ? rows : cstate.feed.concat(rows);
          cstate.feedHasMore = rows.length === PAGE_SIZE;
          if (rows.length) {
            var last = rows[rows.length - 1];
            cstate.feedCursor = { created_at: last.created_at, id: last.id };
          }
        }
        renderAll();
      });
    }).catch(function (e) {
      cstate.feedLoading = false;
      cstate.feedError = humanizeError(e && e.message);
      renderAll();
    });
  }

  function loadLeaderboard() {
    if (cstate.demoData) {
      cstate.lbLoading = false;
      cstate.lbError = "";
      cstate.leaderboard = (cstate.demoData.leaderboard && cstate.demoData.leaderboard[cstate.lbPeriod]) || [];
      renderAll();
      return Promise.resolve();
    }
    cstate.lbLoading = true;
    cstate.lbError = "";
    renderAll();
    return init().then(function () {
      return cstate.client.rpc("get_leaderboard", { p_period: cstate.lbPeriod, p_limit: 50 });
    }).then(function (res) {
      cstate.lbLoading = false;
      if (res.error) cstate.lbError = humanizeError(res.error.message);
      else cstate.leaderboard = res.data || [];
      renderAll();
    }).catch(function (e) {
      cstate.lbLoading = false;
      cstate.lbError = humanizeError(e && e.message);
      renderAll();
    });
  }

  function loadGameFeed(gameId) {
    if (!gameId) return Promise.resolve();
    if (cstate.demoData) {
      var list = (cstate.demoData.gameFeeds && cstate.demoData.gameFeeds[gameId]) || (cstate.demoData.latest || []).slice(0, 3);
      cstate.gameFeeds[gameId] = { loading: false, error: "", items: list, loaded: true };
      renderGameSection(gameId);
      return Promise.resolve();
    }
    cstate.gameFeeds[gameId] = { loading: true, error: "", items: [], loaded: false };
    renderGameSection(gameId);
    return init().then(function () {
      return cstate.client.rpc("get_community_feed", {
        p_mode: "game",
        p_limit: PAGE_SIZE,
        p_game_id: gameId
      });
    }).then(function (res) {
      if (res.error) {
        cstate.gameFeeds[gameId] = { loading: false, error: humanizeError(res.error.message), items: [], loaded: true };
      } else {
        cstate.gameFeeds[gameId] = { loading: false, error: "", items: res.data || [], loaded: true };
      }
      renderGameSection(gameId);
    }).catch(function (e) {
      cstate.gameFeeds[gameId] = { loading: false, error: humanizeError(e && e.message), items: [], loaded: true };
      renderGameSection(gameId);
    });
  }

  function toggleFollow(targetUserId) {
    if (!cstate.session || !cstate.profile) {
      notify("Sign in and pick a username to follow people.");
      return;
    }
    if (targetUserId === cstate.session.user.id) return;
    var isFollowing = !!cstate.followingSet[targetUserId];
    var op = isFollowing
      ? cstate.client.from("follows").delete().eq("follower_id", cstate.session.user.id).eq("followed_id", targetUserId)
      : cstate.client.from("follows").insert({ follower_id: cstate.session.user.id, followed_id: targetUserId });
    op.then(function (res) {
      if (res.error) {
        notify(humanizeError(res.error.message));
      } else {
        if (isFollowing) delete cstate.followingSet[targetUserId];
        else cstate.followingSet[targetUserId] = true;
        notify(isFollowing ? "Unfollowed" : "Following");
        renderAll();
      }
    });
  }

  function openPostModal(gameId) {
    cstate.postGameId = gameId;
    cstate.postQuotes = [];
    cstate.postSelectedKey = "";
    cstate.postError = "";
    cstate.postMessage = "";
    cstate.postLoading = true;
    renderPostModal();

    if (cstate.demoData) {
      cstate.postLoading = false;
      cstate.postQuotes = (cstate.demoData.postQuotes && cstate.demoData.postQuotes[gameId]) || [];
      if (cstate.postQuotes[0]) cstate.postSelectedKey = quoteKey(cstate.postQuotes[0]);
      renderPostModal();
      return;
    }

    init().then(function () {
      return cstate.client
        .from("quotes")
        .select("game_id,market,side,line,price,book,is_stale,updated_at")
        .eq("game_id", gameId)
        .eq("is_stale", false)
        .order("market", { ascending: true });
    }).then(function (res) {
      cstate.postLoading = false;
      if (res.error) {
        cstate.postError = humanizeError(res.error.message);
      } else {
        cstate.postQuotes = (res.data || []).filter(function (q) {
          var t = Date.parse(q.updated_at);
          return !q.is_stale && isFinite(t) && t >= Date.now() - 90 * 60 * 1000;
        });
        if (cstate.postQuotes.length) cstate.postSelectedKey = quoteKey(cstate.postQuotes[0]);
      }
      renderPostModal();
    }).catch(function (e) {
      cstate.postLoading = false;
      cstate.postError = humanizeError(e && e.message);
      renderPostModal();
    });
  }

  function quoteKey(q) {
    return q.market + "|" + q.side;
  }

  function submitPostPick() {
    var q = null;
    for (var i = 0; i < cstate.postQuotes.length; i++) {
      if (quoteKey(cstate.postQuotes[i]) === cstate.postSelectedKey) { q = cstate.postQuotes[i]; break; }
    }
    if (!q) return;
    cstate.postSubmitting = true;
    cstate.postError = "";
    cstate.postMessage = "";
    renderPostModal();

    cstate.client.rpc("post_pick", {
      p_game_id: q.game_id,
      p_market: q.market,
      p_side: q.side,
      p_displayed_price: q.price,
      p_displayed_line: q.market === "moneyline" ? null : q.line
    }).then(function (res) {
      cstate.postSubmitting = false;
      if (res.error) {
        var msg = String(res.error.message || "");
        cstate.postError = humanizeError(msg);
        if (msg.indexOf("PRICE_CHANGED|") === 0) {
          var parts = msg.split("|");
          q.line = parts[1] ? Number(parts[1]) : null;
          q.price = Number(parts[2]);
          q.book = parts[3] || q.book;
        }
      } else {
        cstate.postMessage = "Posted to community! Locked at " + fmtLine(q.market, q.side, q.line) + " (" + fmtPrice(q.price) + ", " + q.book + ").";
        notify("Posted to community");
        if (cstate.gameFeeds[q.game_id] && cstate.gameFeeds[q.game_id].loaded) {
          loadGameFeed(q.game_id);
        }
      }
      renderPostModal();
    }).catch(function (e) {
      cstate.postSubmitting = false;
      cstate.postError = humanizeError(e && e.message);
      renderPostModal();
    });
  }

  function submitReport() {
    if (!cstate.reportTarget || !cstate.session || !cstate.profile) return;
    cstate.reportBusy = true;
    cstate.reportMsg = "";
    renderReportModal();
    cstate.client.from("reports").insert({
      reporter_id: cstate.session.user.id,
      target_type: cstate.reportTarget.type,
      target_id: cstate.reportTarget.id,
      reason: cstate.reportReason
    }).then(function (res) {
      cstate.reportBusy = false;
      if (res.error) {
        cstate.reportMsg = res.error.code === "23505"
          ? "You already reported this item."
          : humanizeError(res.error.message);
      } else {
        cstate.reportMsg = "Report submitted. Thanks for keeping the community clean.";
        notify("Report submitted");
      }
      renderReportModal();
    });
  }

  function executeDeleteAccount() {
    if (!cstate.client || !cstate.session) return;
    cstate.deleteBusy = true;
    renderAll();
    cstate.client.rpc("delete_my_account").then(function (res) {
      cstate.deleteBusy = false;
      if (res.error) {
        notify(humanizeError(res.error.message));
        renderAll();
        return;
      }
      return cstate.client.auth.signOut().then(function () {
        cstate.session = null;
        resetModeration();
        cstate.profile = null;
        cstate.followingSet = {};
        cstate.confirmDelete = false;
        notify("Your community account and picks have been deleted.");
        renderAll();
      });
    });
  }

  function renderPickCard(p) {
    var pickTxt = fmtLine(p.market, p.side, p.line);
    var isOwn = cstate.session && cstate.session.user && cstate.session.user.id === p.user_id;
    var isFollowing = !!cstate.followingSet[p.user_id];
    var scoreTxt = (p.away_score != null && p.home_score != null)
      ? p.away_abbr + " " + p.away_score + " – " + p.home_abbr + " " + p.home_score
      : "";
    return '<article class="comm-pick-card" data-pick-id="' + esc(p.id) + '">' +
      '<div class="comm-pick-top">' +
        '<button type="button" class="comm-user-btn" data-comm-act="filter-user" data-u="' + esc(p.username) + '">@' + esc(p.username) + "</button>" +
        '<div class="comm-pick-top-right">' +
          (!isOwn && cstate.session && cstate.profile
            ? '<button type="button" class="comm-follow-btn' + (isFollowing ? " on" : "") + '" data-comm-act="toggle-follow" data-uid="' + esc(p.user_id) + '">' + (isFollowing ? "Following" : "Follow") + "</button>"
            : "") +
          '<span class="comm-time muted small">' + esc(fmtRelTime(p.created_at)) + "</span>" +
        "</div>" +
      "</div>" +
      '<div class="comm-pick-main">' +
        '<div class="comm-pick-sel"><b>' + esc(pickTxt) + '</b> <span class="comm-price">' + esc(fmtPrice(p.price)) + '</span> <span class="muted small">' + esc(p.book) + "</span></div>" +
        fmtStatusBadge(p.status, p.net_units) +
      "</div>" +
      '<div class="comm-pick-meta">' +
        '<span class="comm-sport-tag">' + esc(String(p.sport || "").toUpperCase()) + "</span>" +
        '<span>' + esc(p.away_abbr + " @ " + p.home_abbr) + (scoreTxt ? " · " + esc(scoreTxt) : "") + "</span>" +
        (!isOwn && cstate.session && cstate.profile
          ? '<button type="button" class="comm-report-link" data-comm-act="open-report" data-rtype="pick" data-rid="' + esc(p.id) + '" data-rlabel="@' + esc(p.username) + " — " + esc(pickTxt) + '">Report</button>'
          : "") +
      "</div>" +
    "</article>";
  }

  function deleteConfirmHtml(who) {
    if (!cstate.confirmDelete) return "";
    return '<div class="comm-delete-confirm">' +
      '<p class="small">Delete <b>' + esc(who) + '</b> and all posted community picks permanently? Your local My Picks stay untouched.</p>' +
      '<div class="comm-acct-btns">' +
        '<button type="button" class="btn comm-sm-btn comm-danger-btn" data-comm-act="confirm-delete"' + (cstate.deleteBusy ? " disabled" : "") + '>' + (cstate.deleteBusy ? "Deleting…" : "Yes, delete account") + "</button>" +
        '<button type="button" class="btn comm-sm-btn" data-comm-act="cancel-delete">Cancel</button>' +
      "</div>" +
    "</div>";
  }

  function renderAccountBar() {
    var html = '<section class="card comm-account-card">' + authErrorHtml();
    if (cstate.demoData) {
      html += '<div class="comm-demo-banner">Example data for preview — not stored in the live database.</div>';
    }
    if (!cstate.session) {
      html += '<div class="comm-auth-row">' +
        '<div><strong>Join the community</strong><p class="muted small">Browse freely, or sign in to post locked pregame picks and follow other people.</p></div>' +
        '<button type="button" class="btn primary comm-google-btn" data-comm-act="google-signin">Continue with Google</button>' +
      "</div>";
    } else if (!cstate.profile) {
      html += '<div class="comm-username-setup">' +
        '<strong>Choose your public username</strong>' +
        '<p class="muted small">3–20 letters, numbers, or underscores. Only this username is public — never your Google email or name.</p>' +
        '<form class="comm-username-form" data-comm-form="username">' +
          '<input type="text" name="username" maxlength="20" minlength="3" pattern="[A-Za-z0-9_]{3,20}" placeholder="e.g. DunkirkFan" value="' + esc(cstate.usernameInput) + '" required autocomplete="off">' +
          '<button type="submit" class="btn primary"' + (cstate.usernameBusy ? " disabled" : "") + '>' + (cstate.usernameBusy ? "Saving…" : "Save username") + "</button>" +
        "</form>" +
        (cstate.usernameError ? '<p class="comm-err">' + esc(cstate.usernameError) + "</p>" : "") +
        '<div class="comm-acct-btns">' +
          '<button type="button" class="btn comm-sm-btn" data-comm-act="sign-out">Sign out</button>' +
          '<button type="button" class="btn comm-sm-btn comm-danger-btn" data-comm-act="ask-delete">Delete account</button>' +
        "</div>" +
      "</div>" + deleteConfirmHtml("this account");
    } else {
      html += '<div class="comm-signed-in">' +
        '<div><span class="muted small">Signed in as</span> <strong>@' + esc(cstate.profile.username) + "</strong></div>" +
        '<div class="comm-acct-btns">' +
          '<button type="button" class="btn comm-sm-btn" data-comm-act="sign-out">Sign out</button>' +
          '<button type="button" class="btn comm-sm-btn comm-danger-btn" data-comm-act="ask-delete">Delete account</button>' +
        "</div>" +
      "</div>";
      html += deleteConfirmHtml("@" + cstate.profile.username);
    }
    html += '<p class="comm-privacy-note muted small">Privacy: <b>My Picks</b> stays private on this device. Community picks are public under your username only, lock at the displayed line before game time, and cannot be edited or deleted after posting. <a class="comm-privacy-link" href="./privacy.html">Privacy policy</a></p>';
    html += "</section>";
    return html;
  }

  var modState = emptyModState();
  var modAuthSeq = 0;
  var modListSeq = 0;

  function emptyModState() {
    return {
      allowed: false, uid: null, reports: [], total: 0, hasMore: false,
      loading: false, busy: false, error: "", message: "", confirmId: null, confirmAction: ""
    };
  }

  function resetModeration() {
    modAuthSeq++;
    modListSeq++;
    modState = emptyModState();
    if (cstate.tab === "reports") cstate.tab = "latest";
  }

  function canModerate() {
    if (cstate.demoData) return modState.allowed;
    return modState.allowed && !!cstate.session && !!cstate.session.user &&
      cstate.session.user.id === modState.uid;
  }

  function refreshModeration() {
    var uid = cstate.session && cstate.session.user ? cstate.session.user.id : null;
    if (!uid || cstate.demoData) {
      resetModeration();
      return;
    }
    if (modState.uid !== uid) resetModeration();
    if (!cstate.client || typeof cstate.client.rpc !== "function") return;
    var seq = ++modAuthSeq;
    Promise.resolve().then(function () {
      if (seq !== modAuthSeq) return null;
      return cstate.client.rpc("community_is_moderator");
    }).then(function (res) {
      if (seq !== modAuthSeq) return;
      if (!cstate.session || !cstate.session.user || cstate.session.user.id !== uid) return;
      if (res && !res.error && res.data === true) {
        modState.allowed = true;
        modState.uid = uid;
      } else {
        resetModeration();
      }
      renderCommunityRoot();
    }).catch(function () {
      if (seq !== modAuthSeq) return;
      resetModeration();
      renderCommunityRoot();
    });
  }

  function moderationError(msg) {
    var s = String(msg || "Something went wrong. Please try again.");
    var m = /^(FORBIDDEN|REPORT_NOT_FOUND|REPORT_CLOSED|PROFILE_NOT_FOUND|PROTECTED_USER): (.*)$/.exec(s);
    return m ? m[2] : s;
  }

  function loseModeration(error) {
    if (!error) return false;
    if (error.code === "42501" || /^FORBIDDEN:/.test(String(error.message || ""))) {
      resetModeration();
      renderAll();
      return true;
    }
    return false;
  }

  function loadModerationReports(more) {
    if (!canModerate()) return Promise.resolve();
    if (more && (modState.loading || !modState.hasMore || !modState.reports.length)) return Promise.resolve();
    if (cstate.demoData) {
      modState.reports = (cstate.demoData.reports || []).slice();
      modState.total = modState.reports.length;
      modState.hasMore = false;
      renderCommunityRoot();
      return Promise.resolve();
    }
    var seq = ++modListSeq;
    var params = { p_limit: 20 };
    if (more) {
      var last = modState.reports[modState.reports.length - 1];
      params.p_before_created_at = last.created_at;
      params.p_before_id = last.id;
    }
    modState.loading = true;
    modState.error = "";
    renderCommunityRoot();
    return Promise.resolve().then(function () {
      return cstate.client.rpc("moderator_list_reports", params);
    }).then(function (res) {
      if (seq !== modListSeq || !canModerate()) return;
      modState.loading = false;
      if (res && res.error) {
        if (loseModeration(res.error)) return;
        modState.error = moderationError(res.error.message);
      } else if (!res || !res.data || !Array.isArray(res.data.reports)) {
        modState.error = "Could not load reports. Please try again.";
      } else {
        var incoming = res.data.reports;
        if (more) {
          var seen = {};
          modState.reports.forEach(function (r) { seen[r.id] = true; });
          modState.reports = modState.reports.concat(incoming.filter(function (r) { return !seen[r.id]; }));
        } else {
          modState.reports = incoming.slice();
        }
        modState.hasMore = !!res.data.has_more;
        modState.total = Number(res.data.total) || 0;
      }
      renderCommunityRoot();
    }).catch(function (e) {
      if (seq !== modListSeq || !canModerate()) return;
      modState.loading = false;
      modState.error = moderationError(e && e.message);
      renderCommunityRoot();
    });
  }

  function modButton(r, action, label, primary) {
    return '<button type="button" class="btn comm-sm-btn' + (primary ? " primary" : "") +
      '" data-comm-act="' + action + '" data-rid="' + esc(r.id) + '"' +
      (modState.busy || modState.loading ? " disabled" : "") + ">" + label + "</button>";
  }

  function renderModeration() {
    if (!canModerate()) return "";
    var html = '<section class="comm-moderation" aria-label="Moderator reports">' +
      '<div class="comm-mod-head"><div><h3>Open reports' +
      (!modState.loading || modState.reports.length ? ' <span class="comm-badge comm-mod-badge">' + esc(modState.total) + "</span>" : "") +
      '</h3><p class="muted small">Only moderators can see this review queue.</p></div>' +
      '<button type="button" class="btn comm-sm-btn" data-comm-act="mod-refresh"' +
      (modState.busy || modState.loading ? " disabled" : "") + ">Refresh</button></div>";
    if (modState.message) html += '<p class="comm-mod-message" role="status">' + esc(modState.message) + "</p>";
    if (modState.error) html += '<p class="comm-err" role="alert">' + esc(modState.error) + "</p>";

    if (modState.reports.length) {
      html += '<div class="comm-feed-list">' + modState.reports.map(function (r) {
        var reason = REPORT_REASONS.filter(function (x) { return x.key === r.reason; })[0];
        var who = r.username ? "@" + r.username : "Deleted account or item";
        var out = '<article class="comm-pick-card comm-mod-card" data-report-id="' + esc(r.id) + '">' +
          '<div class="comm-pick-top"><strong>' + esc(who) + '</strong><span class="comm-time muted small">' + esc(fmtRelTime(r.created_at)) + "</span></div>" +
          '<div class="comm-mod-tags"><span class="comm-badge comm-mod-badge">' + esc(reason ? reason.label : r.reason) + "</span>" +
          '<span class="muted small">' + (r.target_type === "pick" ? "Reported pick" : "Reported profile") + "</span>" +
          (Number(r.open_count) > 1 ? '<span class="muted small">· ' + esc(r.open_count) + " open reports on this item</span>" : "") +
          (r.is_banned ? '<span class="comm-badge comm-mod-badge">Banned</span>' : "") +
          (r.username_hidden ? '<span class="comm-badge comm-mod-badge">Username hidden</span>' : "") +
          "</div>";
        if (r.pick) {
          out += '<div class="comm-mod-pick"><b>' + esc(fmtLine(r.pick.market, r.pick.side, r.pick.line)) + "</b> " +
            esc(fmtPrice(r.pick.price)) + '<div class="comm-pick-meta"><span class="comm-sport-tag">' +
            esc(String(r.pick.sport || "").toUpperCase()) + "</span><span>" +
            esc(r.pick.away_abbr + " @ " + r.pick.home_abbr) + "</span></div></div>";
        }
        if (modState.confirmId === r.id) {
          var ban = modState.confirmAction === "ban";
          out += '<div class="comm-delete-confirm" role="group" aria-label="Confirm moderation action"><p class="small">' +
            (ban
              ? "Ban <b>" + esc(who) + "</b>? They won't be able to post or rejoin with the same email, and their picks will be removed from the community feed and leaderboard. All open reports about this user will be closed."
              : "Hide the username of <b>" + esc(who) + "</b>? It will be replaced with a generic username. Open reports about this item and this user's username will be closed.") +
            '</p><div class="comm-mod-actions">' +
            modButton(r, "mod-confirm", modState.busy ? "Saving…" : (ban ? "Yes, ban user" : "Yes, hide username"), true) +
            modButton(r, "mod-cancel", "Cancel", false) + "</div></div>";
        } else {
          out += '<div class="comm-mod-actions">' +
            modButton(r, "mod-dismiss", "Dismiss", false) +
            modButton(r, "mod-reviewed", "Mark reviewed", false);
          if (r.target_user_id && !r.is_protected) {
            if (!r.username_hidden) out += modButton(r, "mod-hide_username", "Hide username", false);
            if (!r.is_banned) out += modButton(r, "mod-ban", "Ban user", false);
          }
          out += "</div>";
        }
        return out + "</article>";
      }).join("") + "</div>";
    } else if (modState.loading) {
      html += '<p class="loading">Loading reports…</p>';
    } else if (!modState.error) {
      html += '<section class="card comm-empty"><p>No open reports.</p></section>';
    }
    if (modState.hasMore) {
      html += '<div class="comm-more-wrap"><button type="button" class="btn comm-more-btn" data-comm-act="mod-more"' +
        (modState.loading || modState.busy ? " disabled" : "") + ">" +
        (modState.loading ? "Loading…" : "Load 20 more") + "</button></div>";
    }
    return html + "</section>";
  }

  function resolveModerationReport(r, action) {
    if (!canModerate() || modState.busy || modState.loading) return;
    var messages = {
      dismiss: "Report dismissed.",
      reviewed: "Report marked as reviewed.",
      hide_username: "Username hidden.",
      ban: "User banned."
    };
    if (cstate.demoData) {
      cstate.demoData.reports = (cstate.demoData.reports || []).filter(function (x) {
        if (x.id === r.id) return false;
        if (action === "ban" && x.target_user_id === r.target_user_id) return false;
        if (action === "hide_username" && x.target_user_id === r.target_user_id &&
            ((x.target_type === r.target_type && x.target_id === r.target_id) || x.reason === "offensive_username")) return false;
        return true;
      });
      modState.confirmId = null;
      modState.confirmAction = "";
      modState.message = messages[action];
      loadModerationReports(false);
      return;
    }
    var state = modState;
    modState.busy = true;
    modState.error = "";
    modState.message = "";
    renderCommunityRoot();
    Promise.resolve().then(function () {
      return cstate.client.rpc("moderator_resolve_report", { p_report_id: r.id, p_action: action });
    }).then(function (res) {
      if (state !== modState || !canModerate()) return;
      modState.busy = false;
      modState.confirmId = null;
      modState.confirmAction = "";
      if (!res || res.error) {
        var err = res && res.error;
        if (loseModeration(err)) return;
        modState.error = moderationError(err && err.message);
        renderCommunityRoot();
        return;
      }
      modState.message = messages[action];
      return loadModerationReports(false);
    }).catch(function (e) {
      if (state !== modState || !canModerate()) return;
      modState.busy = false;
      modState.confirmId = null;
      modState.confirmAction = "";
      modState.error = moderationError(e && e.message);
      renderCommunityRoot();
    });
  }

  function handleModerationClick(t, act) {
    if (!canModerate()) return;
    if (act === "mod-refresh") {
      if (modState.busy || modState.loading) return;
      modState.confirmId = null;
      modState.message = "";
      loadModerationReports(false);
      return;
    }
    if (act === "mod-more") {
      if (!modState.busy) loadModerationReports(true);
      return;
    }
    if (modState.busy || modState.loading) return;
    var id = t.getAttribute("data-rid");
    var r = modState.reports.filter(function (x) { return x.id === id; })[0];
    if (!r) return;
    var action = act.slice(4);
    if (action === "cancel") {
      modState.confirmId = null;
      modState.confirmAction = "";
      renderCommunityRoot();
    } else if (action === "dismiss" || action === "reviewed") {
      resolveModerationReport(r, action);
    } else if (action === "hide_username" || action === "ban") {
      if (!r.target_user_id || r.is_protected) return;
      modState.confirmId = id;
      modState.confirmAction = action;
      renderCommunityRoot();
    } else if (action === "confirm" && modState.confirmId === id) {
      resolveModerationReport(r, modState.confirmAction);
    }
  }

  function renderCommunityRoot() {
    var root = document.getElementById("communityRoot");
    if (!root) return;

    var tabsHtml = '<div class="seg comm-subtabs" role="group" aria-label="Community view">' +
      '<button type="button" data-comm-act="tab" data-k="latest" aria-pressed="' + (cstate.tab === "latest" && !cstate.userFilter) + '">Latest</button>' +
      '<button type="button" data-comm-act="tab" data-k="following" aria-pressed="' + (cstate.tab === "following" && !cstate.userFilter) + '">Following</button>' +
      '<button type="button" data-comm-act="tab" data-k="leaderboard" aria-pressed="' + (cstate.tab === "leaderboard" && !cstate.userFilter) + '">Leaderboard</button>' +
      (canModerate() ? '<button type="button" data-comm-act="tab" data-k="reports" aria-pressed="' + (cstate.tab === "reports") + '">Reports</button>' : "") +
    "</div>";

    var bodyHtml = "";
    if (cstate.userFilter) {
      bodyHtml += '<div class="comm-filter-bar"><span>Showing picks by <b>@' + esc(cstate.userFilter) + '</b></span><button type="button" class="text-link small" data-comm-act="clear-user">Back to feed</button></div>';
    }

    if (cstate.tab === "reports" && canModerate()) {
      bodyHtml += renderModeration();
    } else if (cstate.tab === "leaderboard" && !cstate.userFilter) {
      bodyHtml += '<div class="comm-lb-head">' +
        '<div class="seg comm-period-seg" role="group" aria-label="Leaderboard timeframe">' +
          '<button type="button" data-comm-act="lb-period" data-k="week" aria-pressed="' + (cstate.lbPeriod === "week") + '">This week</button>' +
          '<button type="button" data-comm-act="lb-period" data-k="all" aria-pressed="' + (cstate.lbPeriod === "all") + '">All time</button>' +
        "</div>" +
        '<span class="muted small">Min 10 graded picks · ranked by net units at locked prices</span>' +
      "</div>";

      if (cstate.lbLoading) {
        bodyHtml += '<p class="loading">Loading leaderboard…</p>';
      } else if (cstate.lbError) {
        bodyHtml += '<p class="err">' + esc(cstate.lbError) + "</p>";
      } else if (!cstate.leaderboard.length) {
        bodyHtml += '<section class="card comm-empty"><p>No one has 10 graded picks ' + (cstate.lbPeriod === "week" ? "this week" : "all time") + ' yet.</p><p class="muted small">Post pregame picks from any matchup page to start building a verified record.</p></section>';
      } else {
        bodyHtml += '<div class="table-scroll"><table class="data comm-lb-table"><thead><tr><th>#</th><th>User</th><th>W-L-P</th><th>Net</th><th></th></tr></thead><tbody>';
        for (var i = 0; i < cstate.leaderboard.length; i++) {
          var r = cstate.leaderboard[i];
          var uVal = Number(r.net_units || 0);
          var uCls = uVal > 0 ? "up" : uVal < 0 ? "down" : "";
          var isOwn = cstate.session && cstate.session.user && cstate.session.user.id === r.user_id;
          var isF = !!cstate.followingSet[r.user_id];
          bodyHtml += "<tr>" +
            "<td>" + (i + 1) + "</td>" +
            '<td><button type="button" class="comm-user-btn" data-comm-act="filter-user" data-u="' + esc(r.username) + '">@' + esc(r.username) + "</button></td>" +
            "<td>" + esc(r.wins + "-" + r.losses + (Number(r.pushes) ? "-" + r.pushes : "")) + "</td>" +
            '<td class="' + uCls + '"><b>' + esc(fmtUnits(uVal)) + "</b></td>" +
            '<td>' + (!isOwn && cstate.session && cstate.profile
              ? '<button type="button" class="comm-follow-btn' + (isF ? " on" : "") + '" data-comm-act="toggle-follow" data-uid="' + esc(r.user_id) + '">' + (isF ? "Following" : "Follow") + "</button>"
              : "") + "</td>" +
          "</tr>";
        }
        bodyHtml += "</tbody></table></div>";
      }
    } else {
      if (cstate.tab === "following" && !cstate.session && !cstate.demoData) {
        bodyHtml += '<section class="card comm-empty"><p>Sign in with Google to follow community members and see their latest picks here.</p></section>';
      } else if (cstate.feedLoading && !cstate.feed.length) {
        bodyHtml += '<p class="loading">Loading community picks…</p>';
      } else if (cstate.feedError) {
        bodyHtml += '<p class="err">' + esc(cstate.feedError) + "</p>";
      } else if (!cstate.feed.length) {
        bodyHtml += '<section class="card comm-empty"><p>' +
          (cstate.tab === "following" ? "No picks from people you follow yet." : "No community picks posted yet.") +
          '</p><p class="muted small">Open any upcoming matchup and tap <b>Post to community</b> to lock in a pregame pick.</p></section>';
      } else {
        bodyHtml += '<div class="comm-feed-list">' + cstate.feed.map(renderPickCard).join("") + "</div>";
        if (cstate.feedHasMore) {
          bodyHtml += '<div class="comm-more-wrap"><button type="button" class="btn comm-more-btn" data-comm-act="load-more"' + (cstate.feedLoading ? " disabled" : "") + '>' + (cstate.feedLoading ? "Loading…" : "Load 20 more") + "</button></div>";
        }
      }
    }

    root.innerHTML = renderAccountBar() + tabsHtml + bodyHtml;
  }

  function renderGameSection(gameId) {
    var box = document.querySelector('[data-comm-game-body="' + gameId.replace(/"/g, '\"') + '"]');
    if (!box) return;
    var gf = cstate.gameFeeds[gameId];
    if (!gf || gf.loading) {
      box.innerHTML = '<p class="muted small">Loading community picks for this matchup…</p>';
      return;
    }
    if (gf.error) {
      box.innerHTML = '<p class="comm-err">' + esc(gf.error) + "</p>";
      return;
    }
    var headNote = cstate.demoData ? '<div class="comm-demo-banner">Example data for preview</div>' : "";
    if (!gf.items.length) {
      box.innerHTML = headNote + '<p class="muted small">No community picks posted on this game yet.</p>';
      return;
    }
    box.innerHTML = headNote + '<div class="comm-feed-list">' + gf.items.map(renderPickCard).join("") + "</div>";
  }

  function ensureOverlay(id) {
    var el = document.getElementById(id);
    if (!el) {
      el = document.createElement("div");
      el.id = id;
      el.className = "comm-overlay";
      el.setAttribute("role", "dialog");
      el.setAttribute("aria-modal", "true");
      document.body.appendChild(el);
    }
    return el;
  }

  function renderPostModal() {
    var el = document.getElementById("commPostOverlay");
    if (!cstate.postGameId) {
      if (el) el.hidden = true;
      return;
    }
    el = ensureOverlay("commPostOverlay");
    el.hidden = false;

    var inner = '<div class="comm-modal">' +
      '<div class="comm-modal-head"><h3>Post to community</h3><button type="button" class="comm-close-btn" data-comm-act="close-post" aria-label="Close">✕</button></div>';

    if (cstate.demoData) {
      inner += '<div class="comm-demo-banner">Example data for preview</div>';
    }
    inner += authErrorHtml();

    if (!cstate.session && !cstate.demoData) {
      inner += '<p class="muted small">Sign in with Google and choose a username to post locked pregame picks.</p>' +
        '<button type="button" class="btn primary comm-google-btn" data-comm-act="google-signin">Continue with Google</button>';
    } else if (!cstate.profile && !cstate.demoData) {
      inner += '<p class="muted small">Choose a public username first (3–20 letters, numbers, or underscores).</p>' +
        '<form class="comm-username-form" data-comm-form="username">' +
          '<input type="text" name="username" maxlength="20" minlength="3" pattern="[A-Za-z0-9_]{3,20}" placeholder="Username" value="' + esc(cstate.usernameInput) + '" required autocomplete="off">' +
          '<button type="submit" class="btn primary"' + (cstate.usernameBusy ? " disabled" : "") + '>Save</button>' +
        "</form>" +
        (cstate.usernameError ? '<p class="comm-err">' + esc(cstate.usernameError) + "</p>" : "");
    } else if (cstate.postLoading) {
      inner += '<p class="loading">Loading synced lines…</p>';
    } else if (!cstate.postQuotes.length) {
      inner += '<p class="muted small">No active synced lines are available for this game yet. Lines refresh every 10 minutes before game time.</p>';
    } else {
      inner += '<p class="muted small">Pick one selection to lock at the current synced price. One pick per market per game, up to 20 per day. Cannot be edited or deleted once posted.</p>';
      inner += '<div class="comm-quote-grid">';
      for (var i = 0; i < cstate.postQuotes.length; i++) {
        var q = cstate.postQuotes[i];
        var k = quoteKey(q);
        var sel = k === cstate.postSelectedKey;
        inner += '<button type="button" class="comm-quote-opt' + (sel ? " selected" : "") + '" data-comm-act="select-quote" data-qk="' + esc(k) + '" aria-pressed="' + sel + '">' +
          '<b>' + esc(fmtLine(q.market, q.side, q.line)) + '</b>' +
          '<span>' + esc(fmtPrice(q.price)) + ' · ' + esc(q.book) + '</span>' +
        "</button>";
      }
      inner += "</div>";
      if (cstate.postError) inner += '<p class="comm-err">' + esc(cstate.postError) + "</p>";
      if (cstate.postMessage) inner += '<p class="comm-ok">' + esc(cstate.postMessage) + "</p>";
      inner += '<div class="comm-modal-actions">' +
        '<button type="button" class="btn primary" data-comm-act="submit-post"' + (cstate.postSubmitting || !cstate.postSelectedKey || cstate.demoData ? " disabled" : "") + '>' + (cstate.postSubmitting ? "Locking pick…" : "Lock & post pick") + "</button>" +
        '<button type="button" class="btn" data-comm-act="close-post">Close</button>' +
      "</div>";
    }
    inner += "</div>";
    el.innerHTML = inner;
  }

  function renderReportModal() {
    var el = document.getElementById("commReportOverlay");
    if (!cstate.reportTarget) {
      if (el) el.hidden = true;
      return;
    }
    el = ensureOverlay("commReportOverlay");
    el.hidden = false;
    var opts = REPORT_REASONS.map(function (r) {
      return '<label class="comm-radio"><input type="radio" name="comm_reason" value="' + esc(r.key) + '"' + (cstate.reportReason === r.key ? " checked" : "") + '> ' + esc(r.label) + "</label>";
    }).join("");
    el.innerHTML = '<div class="comm-modal">' +
      '<div class="comm-modal-head"><h3>Report item</h3><button type="button" class="comm-close-btn" data-comm-act="close-report" aria-label="Close">✕</button></div>' +
      '<p class="muted small">' + esc(cstate.reportTarget.label || "") + "</p>" +
      '<div class="comm-radio-list">' + opts + "</div>" +
      (cstate.reportMsg ? '<p class="small">' + esc(cstate.reportMsg) + "</p>" : "") +
      '<div class="comm-modal-actions">' +
        '<button type="button" class="btn primary" data-comm-act="submit-report"' + (cstate.reportBusy ? " disabled" : "") + '>' + (cstate.reportBusy ? "Sending…" : "Submit report") + "</button>" +
        '<button type="button" class="btn" data-comm-act="close-report">Cancel</button>' +
      "</div>" +
    "</div>";
  }

  function renderAll() {
    renderCommunityRoot();
    renderPostModal();
    renderReportModal();
  }

  function handleClick(e) {
    var t = e.target && e.target.closest ? e.target.closest("[data-comm-act]") : null;
    if (!t) return;
    var act = t.getAttribute("data-comm-act");
    if (act && act.indexOf("mod-") === 0) { handleModerationClick(t, act); return; }
    if (act === "google-signin") signInWithGoogle();
    else if (act === "sign-out") signOut();
    else if (act === "ask-delete") { cstate.confirmDelete = true; renderAll(); }
    else if (act === "cancel-delete") { cstate.confirmDelete = false; renderAll(); }
    else if (act === "confirm-delete") executeDeleteAccount();
    else if (act === "tab") {
      var nextTab = t.getAttribute("data-k") || "latest";
      if (nextTab === "reports" && !canModerate()) return;
      cstate.tab = nextTab;
      cstate.userFilter = null;
      modState.confirmId = null;
      if (cstate.tab === "reports") {
        if (!modState.busy) loadModerationReports(false);
        else renderAll();
      }
      else if (cstate.tab === "leaderboard") loadLeaderboard();
      else loadFeed(true);
    }
    else if (act === "lb-period") {
      cstate.lbPeriod = t.getAttribute("data-k") === "all" ? "all" : "week";
      loadLeaderboard();
    }
    else if (act === "load-more") loadFeed(false);
    else if (act === "filter-user") {
      cstate.userFilter = t.getAttribute("data-u");
      cstate.tab = "latest";
      loadFeed(true);
    }
    else if (act === "clear-user") {
      cstate.userFilter = null;
      loadFeed(true);
    }
    else if (act === "toggle-follow") toggleFollow(t.getAttribute("data-uid"));
    else if (act === "select-quote") { cstate.postSelectedKey = t.getAttribute("data-qk") || ""; renderPostModal(); }
    else if (act === "submit-post") submitPostPick();
    else if (act === "close-post") { cstate.postGameId = null; renderPostModal(); }
    else if (act === "open-report") {
      cstate.reportTarget = {
        type: t.getAttribute("data-rtype") || "pick",
        id: t.getAttribute("data-rid"),
        label: t.getAttribute("data-rlabel") || ""
      };
      cstate.reportReason = "offensive_username";
      cstate.reportMsg = "";
      renderReportModal();
    }
    else if (act === "close-report") { cstate.reportTarget = null; renderReportModal(); }
    else if (act === "submit-report") submitReport();
  }

  // The page redraws itself now and then; keep what someone is typing.
  function handleInput(e) {
    if (e.target && e.target.name === "username" && e.target.closest && e.target.closest('[data-comm-form="username"]')) cstate.usernameInput = e.target.value;
  }

  function handleChange(e) {
    if (e.target && e.target.name === "comm_reason") {
      cstate.reportReason = e.target.value;
    }
  }

  function handleSubmit(e) {
    var form = e.target && e.target.closest ? e.target.closest('[data-comm-form="username"]') : null;
    if (!form) return;
    e.preventDefault();
    var inp = form.querySelector('input[name="username"]');
    cstate.usernameInput = inp ? inp.value : "";
    submitUsername(cstate.usernameInput);
  }

  if (typeof document !== "undefined") {
    document.addEventListener("click", handleClick);
    document.addEventListener("change", handleChange);
    document.addEventListener("input", handleInput);
    document.addEventListener("submit", handleSubmit);
  }

  global.RussdexCommunity = {
    SUPABASE_URL: SUPABASE_URL,
    SUPABASE_SDK_URL: SUPABASE_SDK_URL,
    mountResults: function () {
      init().then(function () {
        if (cstate.tab === "reports" && canModerate()) return loadModerationReports(false);
        if (cstate.tab === "leaderboard") return loadLeaderboard();
        return loadFeed(true);
      }).catch(function () {
        var root = document.getElementById("communityRoot");
        if (root) root.innerHTML = '<p class="err">Could not load community picks right now. Try refreshing.</p>';
      });
    },
    openPost: function (gameId) {
      openPostModal(gameId);
    },
    loadMatchup: function (gameId) {
      loadGameFeed(gameId);
    },
    completeAuthReturn: function () {
      return init().catch(function () {});
    },
    _fmtLine: fmtLine,
    _fmtPrice: fmtPrice,
    _fmtUnits: fmtUnits,
    _humanizeError: humanizeError
  };
  var localHost = "";
  try { localHost = String(global.location && global.location.hostname || "").toLowerCase(); } catch (e) {}
  if (localHost === "localhost" || localHost === "127.0.0.1" || localHost === "[::1]") {
    global.RussdexCommunity.setDemoData = function (data) {
      cstate.demoData = data || null;
      cstate.ready = true;
      resetModeration();
      if (data && data.moderator === true) {
        modState.allowed = true;
        if (data.demoUser) {
          cstate.session = { user: { id: data.demoUser.user_id } };
          cstate.profile = data.demoUser;
          modState.uid = data.demoUser.user_id;
        }
        cstate.tab = "reports";
        modState.reports = (data.reports || []).slice();
        modState.total = modState.reports.length;
      }
      if (data) {
        cstate.feed = (data.latest || []).slice();
        cstate.leaderboard = (data.leaderboard && data.leaderboard[cstate.lbPeriod]) || [];
      }
      renderAll();
      if (data && data.gameFeeds) {
        Object.keys(data.gameFeeds).forEach(function (gid) { loadGameFeed(gid); });
      }
    };
  }
})(typeof window !== "undefined" ? window : globalThis);
