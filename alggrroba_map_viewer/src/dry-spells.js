// Measure the longest run *inside* each reporting year. For a selected area,
// daily totals are area-weighted before applying the threshold, so the dates
// refer to one continuous spell on the area's own rainfall record.
const DAY = 86400000;
const iso = ms => new Date(ms).toISOString().slice(0, 10);

function longest(values, first, last, limit, origin) {
  let run = 0, days = 0, total = 0, amount = 0, finish = -1;
  for (let i = first; i <= last; i++) {
    const mm = values[i];
    if (!Number.isFinite(mm) || mm < 0) return null;
    if (mm >= limit) {
      run = 0;
      total = 0;
    } else {
      run++;
      total += mm;
      if (run > days) {
        days = run;
        finish = i;
        amount = total;
      }
    }
  }
  const begin = finish - days + 1;
  return { days, amount, start: days ? iso(origin + begin * DAY) : null,
    end: days ? iso(origin + finish * DAY) : null,
    boundary: days > 0 && (begin === first || finish === last) };
}

export function dryYears(daily, limit, hydro = false) {
  if (!daily) return [];
  const origin = Date.parse(daily.start), until = Date.parse(daily.end);
  const beginning = year => hydro ? Date.UTC(year - 1, 9, 1) : Date.UTC(year, 0, 1);
  const result = [];
  for (let year = new Date(origin).getUTCFullYear(); beginning(year) <= until; year++) {
    const start = beginning(year), stop = beginning(year + 1) - DAY;
    if (start < origin) continue;
    const through = Math.min(stop, until);
    const row = { year, date: iso(through).slice(0, 7), through: iso(through), partial: stop > until, spells: {} };
    for (const [key, values] of Object.entries(daily.series)) {
      const spell = longest(values, (start - origin) / DAY, (through - origin) / DAY, limit, origin);
      row.spells[key] = spell;
      row[key] = spell?.days ?? null;
    }
    result.push(row);
  }
  return result;
}

export function dryCsv(rows, limit, hydro) {
  const csv = ["terrain_group,year_ending,cycle,dry_below_mm_per_day,observations_through,coverage,days,start,end,rain_during_spell_mm,touches_boundary"];
  for (const row of rows) {
    for (const [key, spell] of Object.entries(row.spells)) {
      csv.push([key, row.year, hydro ? "Oct-Sep" : "Jan-Dec", limit, row.through,
        !spell ? "missing" : row.partial ? "partial" : "complete", spell?.days,
        spell?.start, spell?.end, spell?.amount.toFixed(3), spell?.boundary].join(","));
    }
  }
  return csv.join("\r\n") + "\r\n";
}
