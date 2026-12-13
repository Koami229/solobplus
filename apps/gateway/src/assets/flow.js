/* Progressive enhancement for SOLOB Flow. The forms work without this file. */
(function () {
  function text(id, value) {
    var el = document.getElementById(id);
    if (el && value) el.textContent = value;
  }

  var live = document.getElementById("flow-live");
  if (live) {
    var pollStatus = function () {
      fetch("/staffing/suivi.json", { credentials: "same-origin", headers: { accept: "application/json" } })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (d) { if (d && d.summary) text("flow-live", d.summary); })
        .catch(function () {});
    };
    pollStatus();
    setInterval(pollStatus, 4000);
  }

  var inbox = document.getElementById("flow-inbox");
  if (inbox && window.EventSource) {
    var source = new EventSource("/flux/direct");
    source.onmessage = function (ev) {
      try {
        var d = JSON.parse(ev.data);
        var count = document.getElementById("flux-all") ? d.pending : d.staffing;
        if (typeof count === "number") text("flow-inbox-count", String(count));
      } catch (e) {}
    };
  } else if (inbox) {
    var pollInbox = function () {
      fetch("/staffing/approbations.json", { credentials: "same-origin", headers: { accept: "application/json" } })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (d) { if (d && typeof d.pending === "number") text("flow-inbox-count", String(d.pending)); })
        .catch(function () {});
    };
    pollInbox();
    setInterval(pollInbox, 8000);
  }

  var forms = document.querySelectorAll("form[data-flow]");
  Array.prototype.forEach.call(forms, function (form) {
    form.addEventListener("submit", function (ev) {
      if (!window.fetch || !window.FormData) return;
      ev.preventDefault();
      var data = new FormData(form);
      if (ev.submitter && ev.submitter.name) data.set(ev.submitter.name, ev.submitter.value);
      fetch(form.action, {
        method: "POST",
        body: data,
        credentials: "same-origin",
        headers: { accept: "application/json" }
      }).then(function (r) {
        return r.json().then(function (j) { return { ok: r.ok, body: j }; });
      }).then(function (res) {
        var box = form.querySelector("[data-flow-result]");
        var message = (res.body && (res.body.message || res.body.summary)) || "";
        if (box) box.textContent = message;
        if (res.ok && res.body && res.body.reload) { location.reload(); return; }
        if (res.ok && res.body && res.body.summary) text("flow-live", res.body.summary);
        if (res.ok) {
          var card = form.closest("[data-flow-card]");
          if (card && res.body.status) card.setAttribute("data-state", res.body.status);
        }
      }).catch(function () {
        form.submit();
      });
    });
  });
})();
