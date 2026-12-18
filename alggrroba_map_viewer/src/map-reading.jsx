import React from "react";
import { ReadingGuide, ReadingKey } from "./reading-guide.jsx";
import { mapReading } from "./map-readings.js";
import { terms } from "./terms.jsx";

export function MapReading({item,guide,view}) {
  const {title,legend,sections}=mapReading(item,guide,view);
  if (!sections.some(([,text])=>text)) return null;
  return <ReadingGuide title={title} sections={sections.map(([key,text])=>[key,text && terms(text)])}>
    <ReadingKey legend={legend}/>
  </ReadingGuide>;
}
