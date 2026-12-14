/* Edition enhancement (D71). Plain ES2017, no dependencies, no animation.

   The pages work without this file: an answer is a one-button form that posts
   to the answer service and lands on its result page (D68). This file records a
   tap without leaving the page. It only ever reads text from the page's own
   forms and from the service's JSON reply, and it writes text with textContent,
   never markup. If anything is unexpected (no fetch, a network error, a reply
   that is not the service's JSON) it submits the form the ordinary way, so a
   tap is never lost silently. */
(function () {
  "use strict";
  if (typeof fetch !== "function" || typeof URL !== "function") return;

  // <prefix>/<32 hex token>/<answer id>, as the renderer writes a form action.
  var ACTION = /^(.*)\/([0-9a-f]{32})\/([a-z][a-z0-9_-]{0,15})$/;
  var RESULTS = ["recorded", "already", "failed", "may_have_run", "closed"];
  var MAX_STATE_TOKENS = 16;
  var busy = {};

  function parse(form) {
    try {
      var u = new URL(form.action, document.baseURI);
      var m = ACTION.exec(u.pathname);
      return m ? { origin: u.origin, prefix: m[1], token: m[2], answer: m[3] } : null;
    } catch (e) {
      return null;
    }
  }

  function formsOf(token) {
    return Array.prototype.filter.call(document.querySelectorAll("form.ask-form"), function (f) {
      var p = parse(f);
      return p && p.token === token;
    });
  }

  // The line under an ask. It exists (empty, zero height) before the first tap
  // so a screen reader sees a live region change and not a new element.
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

  // Close an ask: its buttons become what the server renders for a closed ask,
  // the given answer filled and the rest dashed (D56, D62). `chosen` may be null.
  function close(token, chosen) {
    formsOf(token).forEach(function (f) {
      var button = f.querySelector("button");
      var span = document.createElement("span");
      span.className = button.className + (parse(f).answer === chosen ? " ask-answer-chosen" : " ask-answer-off");
      span.textContent = button.textContent;
      f.parentNode.replaceChild(span, f);
    });
  }

  function apply(form, info, reply) {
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

  function submit(form) {
    form.submit();                    // the ordinary D68 navigation
  }

  function onSubmit(ev) {
    var form = ev.target;
    var info = parse(form);
    ev.preventDefault();
    if (!info) return submit(form);
    if (busy[info.token]) return;     // a second tap while the first is in flight
    busy[info.token] = true;
    fetch(form.action, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Accept": "application/json" }
    }).then(function (res) {
      return res.json();
    }).then(function (reply) {
      busy[info.token] = false;
      if (!reply || RESULTS.indexOf(reply.result) < 0) return submit(form);
      apply(form, info, reply);
    }).catch(function () {
      busy[info.token] = false;
      submit(form);
    });
  }

  // Coming back to a page: ask the service which of its asks are already
  // answered (one small GET; it reveals only the answer for tokens this page holds).
  function restore(forms) {
    var first = parse(forms[0]);
    var tokens = [];
    forms.forEach(function (f) {
      var p = parse(f);
      if (p && p.origin === first.origin && p.prefix === first.prefix &&
          tokens.indexOf(p.token) < 0 && tokens.length < MAX_STATE_TOKENS) tokens.push(p.token);
    });
    if (!first || !tokens.length) return;
    fetch(first.origin + first.prefix + "/s/" + tokens.join("/"), {
      method: "GET",
      credentials: "same-origin",
      headers: { "Accept": "application/json" }
    }).then(function (res) {
      return res.ok ? res.json() : null;
    }).then(function (doc) {
      if (!doc || typeof doc.answered !== "object" || !doc.answered) return;
      tokens.forEach(function (token) {
        var a = doc.answered[token];
        if (!a || typeof a.answer !== "string") return;
        var mine = formsOf(token);
        if (!mine.length) return;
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

  var forms = Array.prototype.slice.call(document.querySelectorAll("form.ask-form"));
  if (!forms.length) return;
  forms.forEach(function (f) {
    f.addEventListener("submit", onSubmit);
    noteFor(f.closest(".b-ask") || f.parentNode);
  });
  var first = parse(forms[0]);
  if (first) restore(forms);
})();
