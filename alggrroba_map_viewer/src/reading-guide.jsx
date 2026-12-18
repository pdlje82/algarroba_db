import React from "react";
import "./reading-guide.css";

export function ReadingKey({legend}) {
  if (!legend?.length) return null;
  return <div className="reading-key" aria-label="Map colours">
    {legend.map(({text,color},index)=><span key={index}><i style={{background:color}}/>{text}</span>)}
  </div>;
}

// Keep help in the result itself so touch and keyboard users get the same explanation.
export function ReadingGuide({title,outline,sections,children}) {
  return <div className="reading-guide">
    {outline && <div className="reading-outline">{outline}</div>}
    <details>
      <summary>How to read {title}</summary>
      {children}
      {sections.map(([key,text])=>text && <div className="reading-entry" key={key}>
        <strong>{key}</strong>{text}
      </div>)}
    </details>
  </div>;
}
