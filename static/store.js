(function () {
  "use strict";
  var go = document.getElementById("store-go");
  if (go) {
    var timer = 0, said = document.getElementById("store-says");
    var off = function () { clearTimeout(timer); said.textContent = said.dataset.late; };
    var follow = function () {
      if (navigator.onLine === false) { off(); return; }
      clearTimeout(timer);
      timer = setTimeout(function () {    // still here: the browser never went
        off();
        fetch(go.dataset.unopened, { method: "POST" }).catch(function () {});
      }, 15000);
      location.replace(go.href);          // no step of its own in the history: Back never opens the store again
    };
    go.addEventListener("click", function (e) { e.preventDefault(); follow(); });
    follow();
    return;
  }
  var SEL = "a[data-store][data-look]", all = document.querySelectorAll(SEL);
  if (!all.length || !window.fetch) { return; }
  var near = {}, fresh = {}, busy = false, last = 0, later = 0;
  var GAP = 11000;                           // a little over the studio's own ten seconds (sellers.LOOK_GAP), which start
  all.forEach(function (b) { if (b.hasAttribute("data-look-now")) { near[b.id] = b.dataset.look; } });
  function part(id) { var b = document.getElementById(id); return b && b.closest(".ui-tile, .ui-store-head"); }
  function show(ids) {                       // this page as it is now, only those parts of it
    return fetch(location.href, { credentials: "same-origin" }).then(function (r) { return r.text(); }).then(function (t) {
      var doc = new DOMParser().parseFromString(t, "text/html");
      ids.forEach(function (id) {
        var old = part(id);
        var now = old && (old.matches(".ui-tile") ? doc.getElementById(old.id) : doc.querySelector(".ui-store-head"));
        if (!now) { return; }
        var had = old.contains(document.activeElement);
        now.hidden = old.hidden;
        old.replaceWith(now);
        if (typeof wire === "function") { wire(now); }
        if (had) { var f = now.querySelector(".ui-tile-act a, .ui-store-act a, button"); if (f) { f.focus(); } }
      });
    });
  }
  function look() {
    var ids = Object.keys(near).filter(function (id) { return document.getElementById(id); });
    if (!ids.length || busy || document.visibilityState !== "visible") { return; }
    var early = last + GAP - Date.now();
    if (early > 0) {                         // back too soon after the last look: one more as soon as it may
      if (!later) { later = setTimeout(function () { later = 0; look(); }, early); }
      return;
    }
    busy = true;
    last = Date.now();
    var changed = [];
    ids.reduce(function (before, id) {       // one after the other: the first one's look covers its seller's others too
      return before.then(function () {
        return fetch(near[id], { method: "POST", credentials: "same-origin" });
      }).then(function (r) { return r.ok ? r.json() : {}; }).then(function (j) {
        if (j.changed || fresh[id]) { changed.push(id); }
      }).catch(function () {});
    }, Promise.resolve()).then(function () {
      return changed.length ? show(changed) : null;
    }).catch(function () {}).then(function () {
      busy = false;
      fresh = {};
    });
  }
  document.addEventListener("click", function (e) {
    var a = e.target.closest && e.target.closest("a[data-store]");
    if (!a) { return; }                      // a Buy elsewhere on the page (Buy again) counts for the buttons there are
    (a.matches(SEL) ? [a] : document.querySelectorAll(SEL)).forEach(function (b) {
      near[b.id] = b.dataset.look;
      fresh[b.id] = true;
    });
  });
  document.addEventListener("visibilitychange", look);
  window.addEventListener("focus", look);
  look();                                    // the page opened again, after the store did
})();

