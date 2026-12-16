import React from "react";

export function TreeCoverage({ info, chooseLayer }) {
  return <div className="tree-coverage">
    <b>{info.label}</b>
    <small>{info.detail}</small>
    {info.links.length > 0 && <div>
      {info.links.map(({ id, date, label, coverage }) =>
        <button key={date + id} type="button" onClick={() => chooseLayer(id, date)}
          title={"Open saved score · " + coverage + " of approved mainland"}>View {label}</button>)}
    </div>}
  </div>;
}
