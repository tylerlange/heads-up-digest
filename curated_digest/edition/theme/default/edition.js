/* Edition enhancement. Plain ES2017, no dependencies, no animation.

   The pages work without this file: an answer is a one-button form that posts
   to the answer service and lands on its result page. This file records a
   tap without leaving the page. It only ever reads text from the page's own
   forms and from the service's JSON reply, and it writes text with textContent,
   never markup. If anything is unexpected (no fetch, a network error, a reply
   that is not the service's JSON) it hands the tap to the ordinary page, so a
   tap is never lost silently.

   Two kinds of ask. A card's ask is one-use: the tapped answer becomes
   "check, label" (white on black), the others close, and the ask's status slot
   (one fixed-height line above the buttons) says what happened. The end page's asks (`.b-feedback`) are toggles, one
   button per channel: a tap marks the button ("cross, label"), a second tap
   clears it, and nothing else on the page changes, so there is no line.

   A card's ask may opt in to a change of answer (`.b-switch`, set by the
   renderer from the card's `switch`). Its buttons stay live after a tap: the
   chosen one is marked ("check, label", `aria-pressed` true) and a tap on
   another sends a new POST that the service may accept, so the slot reads
   "Recorded. Tap another to change." A tap on the chosen button sends nothing.
   If a change fails the old answer stays marked and the slot says so; once the
   ask has closed the chosen answer stays marked and the others close.

   A story screen's reaction row ("More like this", "Not for me") is two
   one-use forms like a card's ask, but with no status slot: the chosen button
   reads "check, label", the other closes, and a failed record shows "Not recorded"
   in the tapped button and leaves it open; the next tap retries.

   A layers block (native details) needs no script; the script only keeps one layer open
   at a time in a browser that does not group details by name.

   The script adds three more things, each optional and each silent when it cannot work:
   the next and previous page are prefetched and a horizontal swipe turns the
   page (the Next and Back links stay the way without script); the page asks
   `stamp.json` whether a newer build exists and says so in one line, or
   reloads itself once when its own content changed; and the time the page was
   visible is sent as one beacon when the reader leaves it. Nothing here reads
   card text, and nothing navigates anywhere the reader did not choose. */
(function () {
  "use strict";
  // A layers block is native details elements sharing one name, so the browser keeps one
  // open. Where it does not know `name`, opening one closes the others (toggle events).
  if (typeof document.createElement("details").name !== "string") {
    document.addEventListener("toggle", function (ev) {
      var d = ev.target;
      if (!d || d.tagName !== "DETAILS" || !d.open || !d.getAttribute("name")) return;
      Array.prototype.forEach.call(document.querySelectorAll("details[name]"), function (o) {
        if (o !== d && o.open && o.getAttribute("name") === d.getAttribute("name")) o.open = false;
      });
    }, true);
  }
  if (typeof fetch !== "function" || typeof URL !== "function") return;

  // <prefix>/<32 hex token>/<answer id>, as the renderer writes a form action.
  var ACTION = /^(.*)\/([0-9a-f]{32})\/([a-z][a-z0-9_-]{0,15})$/;
  var RESULTS = ["recorded", "already", "failed", "may_have_run", "closed", "cleared"];
  var MAX_STATE_TOKENS = 16;          // what the service answers in one request
  var CHECK = "\u2713\u00a0", CROSS = "\u2717\u00a0";   // glyph, no-break space
  var GLYPH = /^[\u2713\u2717]\u00a0/;
  var MAY_HAVE_RUN = "May have run. Check first.";
  var busy = {}, touched = {};

  function parse(form) {
    try {
      var u = new URL(form.action, document.baseURI);
      var m = ACTION.exec(u.pathname);
      return m ? { origin: u.origin, prefix: m[1], token: m[2], answer: m[3] } : null;
    } catch (e) {
      return null;
    }
  }

  function allForms() {
    return Array.prototype.slice.call(document.querySelectorAll("form.ask-form"));
  }

  function formsOf(token) {
    return allForms().filter(function (f) {
      var p = parse(f);
      return p && p.token === token;
    });
  }

  function isSwitch(form) {
    return !!form.closest(".b-switch");
  }

  function isToggle(form) {
    return !!form.closest(".b-feedback");
  }

  function labelOf(el) {
    var kept = el.getAttribute("data-label");   // A flashed button's own label
    return kept || el.textContent.replace(GLYPH, "");
  }

  // The status slot of a card's ask, between the question and the buttons. The
  // renderer writes it on every ask; it is made here for a theme that has none.
  // One fixed-height line, so a tap never changes the page's height.
  function slotFor(section) {
    var n = section.querySelector(".ask-slot");
    if (!n) {
      n = document.createElement("p");
      n.className = "ask-slot";
      n.setAttribute("aria-live", "polite");
      var list = section.querySelector(".ask-answers");
      list.parentNode.insertBefore(n, list);
    }
    return n;
  }

  function say(form, parts) {
    if (form.closest(".b-react") || form.closest(".close-row")) return;   // These have no slot; their buttons say it
    var section = form.closest(".b-ask") || form.parentNode;
    var n = slotFor(section);
    while (n.firstChild) n.removeChild(n.firstChild);
    parts.forEach(function (part) {
      if (typeof part === "string") {
        n.appendChild(document.createTextNode(part));
      } else {
        var b = document.createElement("b");
        b.textContent = part.bold;
        n.appendChild(b);
      }
    });
  }

  // Close a card's ask: its buttons become what the server renders for an
  // answered ask. The chosen one reads "check, label" on black; every other is
  // dashed and plain. `chosen` may be null (nothing was chosen).
  function close(token, chosen) {
    formsOf(token).forEach(function (f) {
      var button = f.querySelector("button");
      var label = labelOf(button);
      var span = document.createElement("span");
      var mine = parse(f).answer === chosen;
      span.className = button.className.replace(/\bask-answer-(chosen|off)\b/g, "").trim() +
        (mine ? " ask-answer-chosen" : " ask-answer-off");
      span.textContent = (mine ? CHECK : "") + label;
      f.parentNode.replaceChild(span, f);
    });
    // A close page's row keeps only the answer that stands (the others would crowd a 168px column).
    Array.prototype.slice.call(document.querySelectorAll(".close-row .ask-answer-off")).forEach(function (n) {
      var li = n.parentNode, row = li.closest(".close-row");
      if (chosen && row && row.querySelector(".ask-answer-chosen")) li.parentNode.removeChild(li);
    });
  }

  // The answer id currently marked on a switch ask, or null.
  function chosenOf(token) {
    var found = null;
    formsOf(token).forEach(function (f) {
      var b = f.querySelector("button");
      if (b && b.classList.contains("ask-answer-chosen")) found = parse(f).answer;
    });
    return found;
  }

  // A switch ask's buttons stay live: the chosen one reads "check, label" on
  // black with aria-pressed true, every other is an ordinary open button.
  function choose(token, answer) {
    formsOf(token).forEach(function (f) {
      var button = f.querySelector("button");
      if (!button) return;
      var on = parse(f).answer === answer;
      button.removeAttribute("data-label");
      button.textContent = (on ? CHECK : "") + labelOf(button);
      button.classList.toggle("ask-answer-chosen", on);
      button.setAttribute("aria-pressed", on ? "true" : "false");
    });
  }

  var TAP_TO_CHANGE = " Tap another to change.";

  function applySwitch(form, info, reply) {
    switch (reply.result) {
      case "recorded":
        say(form, [{ bold: CHECK + "Recorded." }, TAP_TO_CHANGE]);
        return choose(info.token, info.answer);
      case "already":
        say(form, [{ bold: "Answered." }, TAP_TO_CHANGE]);
        return choose(info.token, reply.answer);
      case "failed":
        if (chosenOf(info.token) !== null) {   // a change that did not happen
          say(form, [{ bold: "Not changed." }, " Earlier answer stands."]);
          if (form.closest(".close-row")) flash(form);
          return choose(info.token, reply.answer);
        }
        if (form.closest(".close-row")) return flash(form);
        say(form, [{ bold: "Not recorded." }, " Try again."]);
        return;
      case "may_have_run":
        say(form, [MAY_HAVE_RUN]);
        return close(info.token, null);
      default:                        // closed: an answer that was given stays shown
        var kept = chosenOf(info.token);
        say(form, [{ bold: kept === null ? "No longer open" : "Too late to change." }]);
        return close(info.token, kept);
    }
  }

  // A toggle button (the end page): marked is "cross, label" on black.
  function mark(form, on) {
    var button = form.querySelector("button");
    if (!button) return;
    var label = labelOf(button);
    button.textContent = (on ? CROSS : "") + label;
    button.classList.toggle("ask-answer-chosen", on);
    button.setAttribute("aria-pressed", on ? "true" : "false");
  }

  // A toggle that can no longer be tapped: the filled button without a form.
  function freeze(form, on) {
    var button = form.querySelector("button");
    var span = document.createElement("span");
    span.className = "ask-answer " + (on ? "ask-answer-chosen" : "ask-answer-off");
    span.textContent = (on ? CROSS : "") + labelOf(button);
    form.parentNode.replaceChild(span, form);
  }

  // The service's own page tells the truth (it says what did not happen). A GET
  // never records, so this cannot flip a toggle a second time.
  function toPage(form) {
    window.location.assign(form.action);
  }

  // A failed record shows "Not recorded" in the tapped button (textContent, the same
  // box) and leaves it open. The next tap on either button of the ask puts the label back (unflash) and retries.
  // In a close row the button keeps its label (a word does not fit a 66px button): the failure
  // is one short line in the slot of the row's own words, which it replaces until the next tap.
  function rowFail(row) {
    var lab = row.querySelector(".close-lab");
    if (!lab) return;
    var st = lab.querySelector(".close-status");
    if (!st) {
      st = document.createElement("span");
      st.className = "close-status";
      st.textContent = "Not recorded. Try again.";
      lab.appendChild(st);
    }
    row.classList.add("close-failed");
  }

  function rowOk(row) {
    row.classList.remove("close-failed");
    var st = row.querySelector(".close-status");
    if (st) st.parentNode.removeChild(st);
  }

  function flash(form) {
    var row = form.closest(".close-row");
    if (row) return rowFail(row);
    var button = form.querySelector("button");
    if (!button || button.getAttribute("data-label")) return;
    button.setAttribute("data-label", button.textContent);
    button.textContent = "Not recorded";
  }

  function unflash(form) {
    var row = form.closest(".close-row");
    if (row) return rowOk(row);
    var button = form.querySelector("button");
    var label = button && button.getAttribute("data-label");
    if (!label) return;
    button.textContent = label;
    button.removeAttribute("data-label");
  }

  function applyReact(form, info, reply) {
    switch (reply.result) {
      case "recorded":
        return close(info.token, info.answer);
      case "already":
        return close(info.token, reply.answer);
      case "failed":
        return flash(form);
      default:                        // may_have_run, closed: nothing chosen
        return close(info.token, null);
    }
  }

  function apply(form, info, reply) {
    if (form.closest(".b-react")) return applyReact(form, info, reply);
    if (form.closest(".close-row") && !isSwitch(form)) return applyReact(form, info, reply);
    if (isSwitch(form)) return applySwitch(form, info, reply);
    if (isToggle(form)) {
      switch (reply.result) {
        case "recorded":
        case "already":
          return mark(form, true);
        case "cleared":
          return mark(form, false);
        default:                      // failed, may_have_run, closed
          return toPage(form);
      }
    }
    switch (reply.result) {
      case "recorded":
        say(form, [{ bold: CHECK + "Recorded" }]);
        close(info.token, info.answer);
        return;
      case "already":
        say(form, [{ bold: "Already answered" }]);
        close(info.token, reply.answer);
        return;
      case "failed":
        say(form, [{ bold: "Not recorded." }, " Try again."]);
        return;                       // the buttons stay live
      case "may_have_run":
        say(form, [MAY_HAVE_RUN]);
        close(info.token, null);
        return;
      default:                        // closed
        say(form, [{ bold: "No longer open" }]);
        close(info.token, null);
    }
  }

  function fallback(form) {
    if (form.closest(".b-react") || form.closest(".close-row")) return flash(form);   // Say so in the button, stay put
    if (isToggle(form)) return toPage(form);   // a second POST could undo the first
    form.submit();                              // the ordinary form navigation
  }

  function onSubmit(ev) {
    var form = ev.target;
    var info = parse(form);
    ev.preventDefault();
    if (!info) return fallback(form);
    var tapped = form.querySelector("button");
    if (isSwitch(form) && tapped && tapped.classList.contains("ask-answer-chosen")) return;   // already the answer
    if (busy[info.token]) return;     // a second tap while the first is in flight
    formsOf(info.token).forEach(unflash);   // Any button of this ask that says "Not recorded"
    busy[info.token] = touched[info.token] = true;
    if (isSwitch(form)) {             // a slow handler must not look like an ignored tap
      say(form, [chosenOf(info.token) === null ? "Saving\u2026" : "Changing your answer\u2026"]);
    }
    fetch(form.action, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Accept": "application/json" }
    }).then(function (res) {
      return res.json();
    }).then(function (reply) {
      busy[info.token] = false;
      if (!reply || RESULTS.indexOf(reply.result) < 0) return fallback(form);
      apply(form, info, reply);
      noteTap(info, reply);
    }).catch(function () {
      busy[info.token] = false;
      fallback(form);
    });
  }

  // Coming back to a page: ask the service which of its asks are answered (small
  // GETs, at most 16 tokens each; they reveal only the answer for tokens this
  // page holds) and show them as the server would render them.
  function restore(forms) {
    var first = parse(forms[0]);
    if (!first) return;
    var tokens = [];
    forms.forEach(function (f) {
      var p = parse(f);
      if (p && p.origin === first.origin && p.prefix === first.prefix &&
          tokens.indexOf(p.token) < 0) tokens.push(p.token);
    });
    for (var i = 0; i < tokens.length; i += MAX_STATE_TOKENS) {
      restoreBatch(first, tokens.slice(i, i + MAX_STATE_TOKENS));
    }
  }

  function restoreBatch(first, tokens) {
    fetch(first.origin + first.prefix + "/s/" + tokens.join("/"), {
      method: "GET",
      credentials: "same-origin",
      headers: { "Accept": "application/json" }
    }).then(function (res) {
      return res.ok ? res.json() : null;
    }).then(function (doc) {
      if (!doc || typeof doc.answered !== "object" || !doc.answered) return;
      tokens.forEach(function (token) {
        if (touched[token]) return;   // the reader already tapped this one
        var a = doc.answered[token];
        var mine = formsOf(token);
        if (!mine.length) return;
        if (isToggle(mine[0])) {      // marked exactly when the service says so
          if (a && a.state === "started") freeze(mine[0], true);
          else mark(mine[0], !!(a && typeof a.answer === "string"));
          return;
        }
        if (!a || typeof a.answer !== "string") return;
        if (a.state === "started") {
          say(mine[0], [MAY_HAVE_RUN]);
          close(token, null);
        } else if (isSwitch(mine[0])) {   // answered, and the forms stay live
          say(mine[0], [{ bold: "Answered." }, TAP_TO_CHANGE]);
          choose(token, a.answer);
        } else {
          say(mine[0], [{ bold: "Answered" }]);
          close(token, a.answer);
        }
      });
    }).catch(function () { /* the page stays as built */ });
  }

  function answers() {
    if (document.querySelector(".page-close")) return closePage();
    var forms = allForms();
    if (!forms.length) return;
    forms.forEach(function (f) {
      f.addEventListener("submit", onSubmit);
      if (!isToggle(f) && !f.closest(".b-react") && !f.closest(".close-row")) slotFor(f.closest(".b-ask") || f.parentNode);
    });
    if (!document.querySelector(".page-close")) restore(forms);
  }

  // ---- The close page ------------------------------------------------
  //
  // The page is built with every ask still a question and a neutral title; what is true
  // now comes from the service in this file's own requests. `known` maps a token to the
  // answer id given (or "" for an ask that has closed), `statesKnown` says the answer
  // service replied for every token, and only then may the title say how many are left
  // (it never says "Closed" on a guess).
  var known = {}, statesKnown = false;
  var THEN_WHEN = ["today", "tonight", "tomorrow"];
  var CLOSED_TITLE = "Closed. All answered.";

  function serviceBase() {
    var img = document.querySelector("img.seen");
    if (img) {
      try {
        var u = new URL(img.getAttribute("src"), document.baseURI), m = SEEN_PATH.exec(u.pathname);
        if (m && u.origin === window.location.origin) return u.origin + m[1];
      } catch (e) { /* fall through */ }
    }
    var first = allForms().map(parse).filter(Boolean)[0];
    return first && first.origin === window.location.origin ? first.origin + first.prefix : null;
  }

  function closeTokens() {
    var out = [];
    function add(t) { if (/^[0-9a-f]{32}$/.test(t) && out.indexOf(t) < 0) out.push(t); }
    Array.prototype.slice.call(document.querySelectorAll(".page-close [data-token]")).forEach(function (n) {
      add(n.getAttribute("data-token"));
    });
    Array.prototype.slice.call(document.querySelectorAll(".page-close [data-tokens]")).forEach(function (n) {
      n.getAttribute("data-tokens").split(/\s+/).forEach(add);
    });
    return out;
  }

  // The label of the answer that was given, for a row that links to its page; "Done" when the
  // row does not say (an answer from another page or a state the service did not name).
  function linkLabel(row, answer) {
    var lis = Array.prototype.slice.call(row.querySelectorAll(".close-labels li"));
    for (var i = 0; i < lis.length; i += 1) {
      if (lis[i].getAttribute("data-answer") === answer) return lis[i].textContent;
    }
    return "Done";
  }

  // What the page says now, from `known`: each row's state, the title, the "set in motion" box.
  function closeRefresh() {
    var open = 0;
    Array.prototype.slice.call(document.querySelectorAll(".close-rows .close-row")).forEach(function (row) {
      var t = row.getAttribute("data-token");
      if (t && Object.prototype.hasOwnProperty.call(known, t)) {
        row.setAttribute("data-state", "answered");
        var go = row.querySelector(".close-go:not(.ask-answer-chosen)");
        if (go) {       // a row that links to its page: say it was answered
          go.className += " ask-answer-chosen";
          go.textContent = CHECK + linkLabel(row, known[t]);
        }
      }
      if (row.hasAttribute("data-switch") && row.querySelectorAll("form").length < 2) {
        row.removeAttribute("data-switch");      // closed to changes: one answer stands, no second button
        row.classList.remove("b-switch");
      }
      if (row.getAttribute("data-state") === "open") open += 1;
    });
    var more = document.querySelector(".close-more");
    if (more) {
      var rest = (more.getAttribute("data-tokens") || "").split(/\s+/).filter(function (t) {
        return t && !Object.prototype.hasOwnProperty.call(known, t);
      });
      open += rest.length;
      more.hidden = !rest.length;
      if (rest.length) more.textContent = "and " + rest.length + " more \u203a";
    }
    var title = document.querySelector(".close-title");
    if (title && statesKnown && document.querySelector(".close-rows .close-row")) {   // no questions: the title in the file stands
      title.textContent = open ? open + " left to answer" : CLOSED_TITLE;
    }
    var quiet = document.querySelector(".close-quiet");
    if (quiet) {      // closed: one quiet line; the second only when an answer can still be changed
      quiet.hidden = !(statesKnown && !open);
      var sub = quiet.querySelector(".close-quiet-sub");
      if (sub) sub.hidden = !document.querySelector(".close-row[data-switch]");
    }
    closeThen();
  }

  // The box shows the lines whose answers were given, in the order of the groups, as
  // many as the screen holds: each is tried in turn and kept only while the page still
  // fits (it never scrolls), so the room the build's estimate left is used in full. The
  // rest are one "and K more" line. `data-cap` is the build's estimate of what always fits.
  var THEN_MAX = 4;

  function fits() {
    return document.documentElement.scrollHeight <= window.innerHeight;
  }

  function closeThen() {
    var box = document.querySelector(".close-then");
    if (!box) return;
    var lis = Array.prototype.slice.call(box.querySelectorAll("li"));
    var groups = Array.prototype.slice.call(box.querySelectorAll(".then-group"));
    var note = box.querySelector(".then-more");
    var due = lis.filter(function (li) {
      var t = li.getAttribute("data-token");
      return t ? known[t] === li.getAttribute("data-answer") : true;
    });
    lis.forEach(function (li) { li.hidden = true; });
    groups.forEach(function (g) { g.hidden = true; });
    note.hidden = true;
    box.hidden = true;
    var shown = [];
    function draw() {
      lis.forEach(function (li) { li.hidden = shown.indexOf(li) < 0; });
      groups.forEach(function (g) {
        g.hidden = !Array.prototype.some.call(g.querySelectorAll("li"), function (li) { return !li.hidden; });
      });
      var over = due.length - shown.length;
      note.hidden = !over;
      note.textContent = over ? "and " + over + " more" : "";
      box.hidden = !shown.length;
    }
    for (var i = 0; i < due.length && shown.length < THEN_MAX; i += 1) {
      shown.push(due[i]);
      draw();
      if (!fits()) {
        shown.pop();
        draw();
        break;
      }
    }
    while (shown.length && !fits()) {     // the "and K more" line itself must fit too
      shown.pop();
      draw();
    }
  }

  // A tap on this page: remember what it set and redraw.
  function noteTap(info, reply) {
    if (!document.querySelector(".page-close")) return;
    if (reply.result === "recorded") known[info.token] = info.answer;
    else if (reply.result === "already") known[info.token] = reply.answer || "";
    else if (reply.result === "may_have_run" || reply.result === "closed") known[info.token] = known[info.token] || "";
    else return;
    closeRefresh();
  }

  function settleRow(token, answer) {
    var forms = formsOf(token);
    if (!forms.length) return;
    if (!answer) return close(token, null);
    if (isSwitch(forms[0])) return choose(token, answer);
    close(token, answer);
  }

  function getJSON(url) {
    return fetch(url, { method: "GET", credentials: "same-origin", headers: { "Accept": "application/json" } })
      .then(function (res) { return res.ok ? res.json() : Promise.reject(new Error("status")); });
  }

  function closeStates(base) {
    var tokens = closeTokens();
    if (!tokens.length) return Promise.all(tokens).then(function () { return true; });
    var jobs = [];
    for (var i = 0; i < tokens.length; i += MAX_STATE_TOKENS) {
      jobs.push(getJSON(base + "/s/" + tokens.slice(i, i + MAX_STATE_TOKENS).join("/")));
    }
    // Each batch settles on its own: the ones that arrive are applied even when another fails,
    // and the states are only "known" (the title may say Closed) when every batch arrived.
    return Promise.all(jobs.map(function (job) {
      return job.then(function (doc) {
        if (!doc || typeof doc.answered !== "object" || !doc.answered) throw new Error("shape");
        return doc;
      }).then(function (doc) { return { doc: doc }; }, function () { return { failed: true }; });
    })).then(function (results) {
      var failed = false;
      results.forEach(function (res) {
        if (res.failed) { failed = true; return; }
        Object.keys(res.doc.answered).forEach(function (t) {
          var a = res.doc.answered[t];
          if (touched[t] || !a || typeof a.answer !== "string") return;
          if (a.state === "started") { known[t] = known[t] || ""; settleRow(t, null); return; }
          known[t] = a.answer;
          settleRow(t, a.answer);
        });
      });
      statesKnown = !failed;
      return !failed;
    });
  }

  function candidateSlug(opened, id) {
    var re = new RegExp("^" + id.replace(/[^a-z0-9]/g, "\\$&") + "-[1-9][0-9]?$");
    return opened.some(function (s) { return re.test(s); });
  }

  function closeUnopened(base, doc) {
    var row = document.querySelector("[data-unopened]");
    // Only offered once every state is known: the button marks a channel, and a flag the reader
    // already set (or set in another tab) must never be touched by it.
    if (!row || !statesKnown || !doc || !Array.isArray(doc.opened)) return;
    var opened = doc.opened.filter(function (s) { return typeof s === "string"; });
    if (!opened.some(function (s) { return /-[1-9][0-9]?$/.test(s); })) return;   // nothing was read at all
    var cands = Array.prototype.slice.call(row.querySelectorAll(".close-cands li")).filter(function (li) {
      var t = li.getAttribute("data-token");
      return !candidateSlug(opened, li.getAttribute("data-channel")) &&
        !Object.prototype.hasOwnProperty.call(known, t);
    });
    if (!cands.length) return;
    var names = row.querySelector(".close-names"), button = row.querySelector(".close-less");
    function lessLabel() { return cands.length > 1 ? "Less of all " + cands.length : "Less of this"; }
    button.textContent = lessLabel();
    // The names that fit the row's two lines (measured: the row is clamped to two lines), the rest as a count.
    function draw() {
      var titles = cands.map(function (li) { return li.getAttribute("data-title"); });
      // The whole list first, cut only when it does not fit the two lines; then fewer names and
      // a count. "and 1 more" is never written (that name takes about as much room as those words).
      for (var k = titles.length; k >= 0; k -= 1) {
        if (k === titles.length - 1 && k > 0) continue;
        names.textContent = k === titles.length ? titles.join(", ")
          : k ? titles.slice(0, k).join(", ") + " and " + (titles.length - k) + " more"
          : titles.length + " channels";
        if (names.scrollHeight <= names.clientHeight + 1) return;
      }
    }
    row.hidden = false;
    draw();
    var working = false;
    button.addEventListener("click", function () {
      if (working) return;
      working = true;
      rowOk(row);
      button.textContent = lessLabel();
      var left = [];
      cands.reduce(function (p, li) {
        return p.then(function () {
          // "/mark": the service sets the flag or says it already stands; it never clears one.
          return fetch(base + "/" + li.getAttribute("data-token") + "/" + li.getAttribute("data-answer") + "/mark", {
            method: "POST", credentials: "same-origin", headers: { "Accept": "application/json" }
          }).then(function (res) { return res.json(); }).then(function (reply) {
            if (!reply || (reply.result !== "recorded" && reply.result !== "already")) left.push(li);
          }).catch(function () { left.push(li); });
        });
      }, Promise.all([])).then(function () {
        working = false;
        if (!left.length) {
          var span = document.createElement("span");
          span.className = "ask-answer ask-answer-chosen";
          span.textContent = CHECK + lessLabel();
          button.parentNode.replaceChild(span, button);
          return;
        }
        cands = left;
        draw();
        rowFail(row);        // the button keeps its label; the next tap clears the line
      });
    });
  }

  function closeMinutes(doc) {
    if (!doc || typeof doc.first !== "number" || typeof doc.now !== "number") return;
    var mins = Math.round((doc.now - doc.first) / 60);
    var band = document.querySelector(".screen-page");
    if (band && mins >= 1 && mins <= 60) band.textContent = "Read in " + mins + (mins === 1 ? " minute" : " minutes");
  }

  function closePage() {
    var base = serviceBase();
    allForms().forEach(function (f) { f.addEventListener("submit", onSubmit); });
    if (!base) return;
    var date = document.documentElement.getAttribute("data-edition-date");
    var states = closeStates(base).then(closeRefresh, function () { /* stays neutral */ });
    if (!DATE_RE.test(date || "")) return;
    var opened = getJSON(base + "/o/" + date).catch(function () { return null; });
    Promise.all([states, opened]).then(function (done) {
      closeMinutes(done[1]);
      closeUnopened(base, done[1]);
      closeThen();                  // the unopened row took room the lines may have had
    });
  }

  // ---- Turning pages -------------------------------------------------

  var SWIPE_EDGE = 40;      // px: a swipe that starts this close to a side is the reader's own gesture
  var SWIPE_MIN = 60;       // px: the least horizontal travel that turns a page
  var SWIPE_SLOPE = 2;      // horizontal travel must be at least this times the vertical

  // The pager's link, as an absolute URL on this origin, or null.
  function pagerHref(cls) {
    var a = document.querySelector("nav ." + cls);
    if (!a) return null;
    try {
      var u = new URL(a.getAttribute("href"), document.baseURI);
      return u.origin === window.location.origin ? u.href : null;
    } catch (e) {
      return null;
    }
  }

  // A rel=prefetch link fills the browser's cache with the page, so the turn
  // is served from it. Where that is not supported, a plain fetch warms it.
  function prefetch(href) {
    var l = document.createElement("link");
    if (l.relList && l.relList.supports && l.relList.supports("prefetch")) {
      l.rel = "prefetch";
      l.href = href;
      document.head.appendChild(l);
    } else {
      fetch(href, { credentials: "same-origin" }).catch(function () {});
    }
  }

  function zoomed() {
    return !!(window.visualViewport && window.visualViewport.scale > 1.01);
  }

  // A swipe that starts inside something that scrolls sideways belongs to it.
  function scrollsSideways(el) {
    for (; el && el.nodeType === 1 && el !== document.body; el = el.parentElement) {
      if (el.scrollWidth > el.clientWidth + 1) {
        var o = window.getComputedStyle(el).overflowX;
        if (o === "auto" || o === "scroll") return true;
      }
    }
    return false;
  }

  function turning() {
    var next = pagerHref("nav-next"), back = pagerHref("nav-back");
    if (!next && !back) return;
    [next, back].forEach(function (h) { if (h) prefetch(h); });
    var start = null;
    // Passive listeners that never call preventDefault: vertical scroll is untouched.
    document.addEventListener("touchstart", function (ev) {
      start = null;
      if (ev.touches.length !== 1 || zoomed()) return;
      var t = ev.touches[0];
      if (t.clientX < SWIPE_EDGE || t.clientX > window.innerWidth - SWIPE_EDGE) return;
      if (scrollsSideways(ev.target)) return;
      start = { x: t.clientX, y: t.clientY };
    }, { passive: true });
    document.addEventListener("touchcancel", function () { start = null; }, { passive: true });
    document.addEventListener("touchend", function (ev) {
      var from = start, t = ev.changedTouches[0];
      start = null;
      if (!from || !t) return;
      var dx = t.clientX - from.x, dy = t.clientY - from.y;
      if (Math.abs(dx) < SWIPE_MIN || Math.abs(dx) < SWIPE_SLOPE * Math.abs(dy)) return;
      var href = dx < 0 ? next : back;      // a swipe left turns forward, as in a book
      if (href) window.location.assign(href);
    }, { passive: true });
  }

  // ---- Is this page current? ----------------------------------------

  var DATE_RE = /^\d{4}-\d\d-\d\d$/, HASH_RE = /^[0-9a-f]{8,64}$/;
  var READY = "Today's edition is ready";

  // `day` is the stamp's date: it goes in the link's query so a copy of the index
  // the browser kept cannot come back for the same address. The class lets the
  // theme hide the one header the line sits over (the line is out of the flow).
  function readyLine(day) {
    if (document.querySelector(".edition-ready")) return;
    var p = document.createElement("p");
    p.className = "edition-ready";
    p.setAttribute("role", "status");
    var a = document.createElement("a");
    var u = new URL("index.html", document.baseURI);
    u.search = "?d=" + day;
    a.href = u.href;
    a.textContent = READY + " \u203a";
    p.appendChild(a);
    document.body.insertBefore(p, document.body.firstChild);
    document.documentElement.classList.add("edition-stale");
  }

  // One reload per new hash. If storage is blocked there is no guard, so no reload.
  function reloadOnce(hash) {
    var key = "edition-reload:" + hash;
    try {
      if (window.sessionStorage.getItem(key)) return;
      window.sessionStorage.setItem(key, "1");
    } catch (e) {
      return;
    }
    window.location.reload();
  }

  function freshness() {
    var root = document.documentElement;
    var date = root.getAttribute("data-edition-date");
    var slug = root.getAttribute("data-page");
    var hash = root.getAttribute("data-page-hash");
    if (!DATE_RE.test(date || "") || !slug || !HASH_RE.test(hash || "")) return;
    var url = new URL("stamp.json", document.baseURI);
    if (url.origin !== window.location.origin) return;
    var checking = false, again = false;
    function judge(stamp) {
      if (!stamp || typeof stamp.date !== "string" || !DATE_RE.test(stamp.date)) return;
      if (stamp.date > date) return readyLine(stamp.date);
      if (stamp.date !== date || !stamp.pages || typeof stamp.pages !== "object") return;
      if (!Object.prototype.hasOwnProperty.call(stamp.pages, slug)) return;
      var h = stamp.pages[slug];
      if (typeof h === "string" && HASH_RE.test(h) && h !== hash) reloadOnce(h);
    }
    function check() {
      if (checking) { again = true; return; }   // a return mid-check asks again after it
      checking = true;
      fetch(url.href, { cache: "no-store", credentials: "same-origin" }).then(function (res) {
        return res.ok ? res.json() : null;
      }).then(function (stamp) {
        done();
        judge(stamp);
      }).catch(done);   // no answer, no change
    }
    function done() {
      checking = false;
      if (again) { again = false; check(); }
    }
    check();
    window.addEventListener("pageshow", function (ev) { if (ev.persisted) check(); });
    document.addEventListener("visibilitychange", function () {
      if (document.visibilityState === "visible") check();
    });
  }

  // ---- Reading time -------------------------------------------------

  var SEEN_PATH = /^(.*)\/v\/(\d{4}-\d\d-\d\d)\/([^\/]+)$/;
  var DWELL_MAX = 600;                // seconds; what the service accepts

  // One beacon for each stretch of time the page is visible, sent when the
  // stretch ends. The service's address is read from the page's own view
  // beacon, so a site built with `views: false` reports nothing.
  function dwell() {
    var root = document.documentElement;
    var date = root.getAttribute("data-edition-date");
    var slug = root.getAttribute("data-page");
    var img = document.querySelector("img.seen");
    if (!img || !date || !slug || typeof navigator.sendBeacon !== "function") return;
    var base, m;
    try {
      var u = new URL(img.getAttribute("src"), document.baseURI);
      m = SEEN_PATH.exec(u.pathname);
      if (u.origin !== window.location.origin || !m) return;
      base = u.origin + m[1];
    } catch (e) {
      return;
    }
    if (m[2] !== date || m[3] !== slug) return;
    var since = null;
    function begin() {
      if (since === null && document.visibilityState === "visible") since = performance.now();
    }
    function end() {
      if (since === null) return;
      var s = Math.round((performance.now() - since) / 1000);
      since = null;
      s = Math.max(0, Math.min(DWELL_MAX, s));
      navigator.sendBeacon(base + "/d/" + date + "/" + slug + "/" + s);   // POST, no body
    }
    begin();
    document.addEventListener("visibilitychange", function () {
      if (document.visibilityState === "hidden") end(); else begin();
    });
    window.addEventListener("pagehide", end);
    window.addEventListener("pageshow", begin);
  }

  answers();
  turning();
  freshness();
  dwell();
})();
