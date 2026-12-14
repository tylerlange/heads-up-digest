/* Edition enhancement (D71). Plain ES2017, no dependencies, no animation.

   The pages work without this file: an answer is a one-button form that posts
   to the answer service and lands on its result page (D68). This file records a
   tap without leaving the page. It only ever reads text from the page's own
   forms and from the service's JSON reply, and it writes text with textContent,
   never markup. If anything is unexpected (no fetch, a network error, a reply
   that is not the service's JSON) it hands the tap to the ordinary page, so a
   tap is never lost silently.

   Two kinds of ask. A card's ask is one-use: the tapped answer becomes
   "check, label" (white on black), the others close, and a line under the ask
   says what happened. The end page's asks (`.b-feedback`) are toggles, one
   button per channel: a tap marks the button ("cross, label"), a second tap
   clears it, and nothing else on the page changes, so there is no line. */
(function () {
  "use strict";
  if (typeof fetch !== "function" || typeof URL !== "function") return;

  // <prefix>/<32 hex token>/<answer id>, as the renderer writes a form action.
  var ACTION = /^(.*)\/([0-9a-f]{32})\/([a-z][a-z0-9_-]{0,15})$/;
  var RESULTS = ["recorded", "already", "failed", "may_have_run", "closed", "cleared"];
  var MAX_STATE_TOKENS = 16;          // what the service answers in one request
  var CHECK = "\u2713\u00a0", CROSS = "\u2717\u00a0";   // glyph, no-break space
  var GLYPH = /^[\u2713\u2717]\u00a0/;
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

  function isToggle(form) {
    return !!form.closest(".b-feedback");
  }

  function labelOf(el) {
    return el.textContent.replace(GLYPH, "");
  }

  // The line under a card's ask. It exists (empty, zero height) before the first
  // tap so a screen reader sees a live region change and not a new element.
  function noteFor(section) {
    var n = section.querySelector(".ask-note");
    if (!n) {
      n = document.createElement("p");
      n.className = "ask-note";
      n.setAttribute("aria-live", "polite");
      section.appendChild(n);
    }
    return n;
  }

  function say(form, parts) {
    var section = form.closest(".b-ask") || form.parentNode;
    var n = noteFor(section);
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
  // dashed and plain. `chosen` may be null (nothing was chosen). The
  // recommendation line goes: it was advice for an open question.
  function close(token, chosen) {
    formsOf(token).forEach(function (f) {
      var button = f.querySelector("button");
      var label = labelOf(button);
      var section = f.closest(".b-ask");
      var rec = section && section.querySelector(".ask-rec");
      if (rec && rec.parentNode) rec.parentNode.removeChild(rec);
      var span = document.createElement("span");
      var mine = parse(f).answer === chosen;
      span.className = button.className.replace(/\bask-answer-(chosen|off)\b/g, "").trim() +
        (mine ? " ask-answer-chosen" : " ask-answer-off");
      span.textContent = (mine ? CHECK : "") + label;
      f.parentNode.replaceChild(span, f);
    });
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

  function apply(form, info, reply) {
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
    var label = typeof reply.label === "string" ? reply.label : info.answer;
    switch (reply.result) {
      case "recorded":
        say(form, ["Recorded: ", { bold: label }]);
        close(info.token, info.answer);
        return;
      case "already":
        say(form, ["Already answered: ", { bold: label }]);
        close(info.token, reply.answer);
        return;
      case "failed":
        say(form, [{ bold: "Not recorded." }, " Try again."]);
        return;                       // the buttons stay live
      case "may_have_run":
        say(form, ["May have run. Check before tapping again."]);
        close(info.token, null);
        return;
      default:                        // closed
        say(form, ["No longer open."]);
        close(info.token, null);
    }
  }

  function fallback(form) {
    if (isToggle(form)) return toPage(form);   // a second POST could undo the first
    form.submit();                              // the ordinary D68 navigation
  }

  function onSubmit(ev) {
    var form = ev.target;
    var info = parse(form);
    ev.preventDefault();
    if (!info) return fallback(form);
    if (busy[info.token]) return;     // a second tap while the first is in flight
    busy[info.token] = touched[info.token] = true;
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
        var section = mine[0].closest(".b-ask");
        var alone = section && section.querySelectorAll("form.ask-form, .ask-answer-chosen").length ===
          mine.length;               // one ask in the section: say what was chosen
        if (a.state === "started") {
          close(token, null);
          if (alone) say(mine[0], ["May have run. Check before tapping again."]);
        } else {
          if (alone) say(mine[0], ["Answered: ", { bold: typeof a.label === "string" ? a.label : a.answer }]);
          close(token, a.answer);
        }
      });
    }).catch(function () { /* the page stays as built */ });
  }

  var forms = allForms();
  if (!forms.length) return;
  forms.forEach(function (f) {
    f.addEventListener("submit", onSubmit);
    if (!isToggle(f)) noteFor(f.closest(".b-ask") || f.parentNode);
  });
  restore(forms);
})();
