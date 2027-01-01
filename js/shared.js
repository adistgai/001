// Wspolne helpery paneli DAWID (Supabase + tabele HTML).
// Wymaga config.js (window.DAWID_SUPABASE_*) zaladowanego przed tym plikiem.
// Nowe panele powinny korzystac z window.DAWID zamiast kopiowac te funkcje.
window.DAWID = (function () {
  function supabaseUrl() { return window.DAWID_SUPABASE_URL || ""; }
  function anonKey() { return window.DAWID_SUPABASE_ANON_KEY || ""; }
  function fmt2(x) { return x.toFixed(2).replace(".", ","); }
  function fmt3(x) { return x.toFixed(3).replace(".", ","); }
  function fmtPct(x) { return (x * 100).toFixed(1).replace(".", ",") + "%"; }
  function points(s) { return s.w * 3 + s.d; }

  // Mecze z Supabase (paginacja po 1000), tylko rozegrane.
  // params: country, league (opcjonalne), from, to, order, select (domyślnie
  // date,home,away,ft_home,ft_away), orTeam (szukaj w gospodarzach i gościach),
  // hasOdds, minOddsHome, maxOddsHome, cap (maks. pobranych wierszy).
  async function fetchMatchesPaged(params) {
    const rows = [];
    const pageSize = 1000;
    let offset = 0;
    for (;;) {
      let qs = "select=" + (params.select || "date,home,away,ft_home,ft_away");
      if (params.country) { qs += "&country=eq." + encodeURIComponent(params.country); }
      if (params.league) { qs += "&league=eq." + encodeURIComponent(params.league); }
      qs += "&ft_home=not.is.null&order=" + (params.order || "date.asc")
        + "&limit=" + pageSize + "&offset=" + offset;
      if (params.from) { qs += "&date=gte." + params.from; }
      if (params.to) { qs += "&date=lte." + params.to; }
      if (params.orTeam) {
        const t = encodeURIComponent("*" + params.orTeam + "*");
        qs += "&or=(home.ilike." + t + ",away.ilike." + t + ")";
      }
      if (params.hasOdds) { qs += "&odds_home=not.is.null"; }
      if (params.minOddsHome) { qs += "&odds_home=gte." + encodeURIComponent(params.minOddsHome); }
      if (params.maxOddsHome) { qs += "&odds_home=lte." + encodeURIComponent(params.maxOddsHome); }
      const res = await fetch(supabaseUrl() + "/rest/v1/matches?" + qs, {
        headers: { "apikey": anonKey(), "Authorization": "Bearer " + anonKey() }
      });
      if (!res.ok) { throw new Error("HTTP " + res.status); }
      const page = await res.json();
      rows.push.apply(rows, page);
      if (page.length < pageSize) { break; }
      offset += page.length;
      if (params.cap && rows.length >= params.cap) { break; }
    }
    return params.cap ? rows.slice(0, params.cap) : rows;
  }

  // Listy kraj -> liga z LEAGUE_CATALOG (dostepny z pierwszego skryptu strony).
  function fillCountryLeague(countrySel, leagueSel, defaultCountry) {
    const countries = [];
    LEAGUE_CATALOG.forEach(function (e) {
      if (!countries.includes(e.country)) { countries.push(e.country); }
    });
    countries.sort().forEach(function (c) {
      const opt = document.createElement("option");
      opt.value = c; opt.textContent = c;
      countrySel.appendChild(opt);
    });
    countrySel.value = defaultCountry || "poland";
    function fillLeagues() {
      leagueSel.innerHTML = "";
      LEAGUE_CATALOG.filter(function (e) { return e.country === countrySel.value; }).forEach(function (e) {
        const opt = document.createElement("option");
        opt.value = e.league; opt.textContent = e.league;
        leagueSel.appendChild(opt);
      });
    }
    countrySel.addEventListener("change", fillLeagues);
    fillLeagues();
    return fillLeagues;
  }

  function setHead(id, labels) {
    const el = document.getElementById(id);
    el.innerHTML = "";
    const tr = document.createElement("tr");
    labels.forEach(function (label) {
      const th = document.createElement("th");
      th.textContent = label;
      tr.appendChild(th);
    });
    el.appendChild(tr);
  }

  function addRow(tbody, cells) {
    const tr = document.createElement("tr");
    cells.forEach(function (v) {
      const td = document.createElement("td");
      td.textContent = String(v);
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  }

  // Poziome bary wykresu: items = [{label, text, frac 0..1}]
  function barChart(container, items) {
    container.innerHTML = "";
    items.forEach(function (it) {
      const row = document.createElement("div");
      row.className = "bar-row";
      const lab = document.createElement("div");
      lab.className = "bar-lab";
      lab.style.width = "190px";
      lab.textContent = it.label;
      const track = document.createElement("div");
      track.className = "bar-track";
      const fill = document.createElement("div");
      fill.className = "bar-fill";
      fill.style.width = (Math.max(0, Math.min(1, it.frac || 0)) * 100).toFixed(1) + "%";
      track.appendChild(fill);
      const val = document.createElement("div");
      val.className = "bar-val";
      val.textContent = it.text;
      row.appendChild(lab); row.appendChild(track); row.appendChild(val);
      container.appendChild(row);
    });
  }

  return {
    supabaseUrl: supabaseUrl,
    anonKey: anonKey,
    fmt2: fmt2,
    fmt3: fmt3,
    fmtPct: fmtPct,
    points: points,
    fetchMatchesPaged: fetchMatchesPaged,
    fillCountryLeague: fillCountryLeague,
    setHead: setHead,
    addRow: addRow,
    barChart: barChart
  };
})();
