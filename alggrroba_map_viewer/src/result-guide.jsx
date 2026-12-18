import React from "react";
import { ReadingGuide, ReadingKey } from "./reading-guide.jsx";
import { localReading } from "./result-guides.js";

export function LocalResultGuide({editing=false,...scale}) {
  const {title,outline,sections,legend}=localReading(scale);
  if (scale.kind==="terrain") {
    sections.push(["Runoff paths",<>
      <ReadingKey legend={[{text:"Mapped",color:"#36dfff"},{text:"Partial",color:"#ffb35d"}]}/>
      Lines trace potential runoff once the upstream area reaches the chosen threshold. Amber means the catchment touches the survey edge or a gap. More land may drain here. Blank ground outside coverage has no reading.
    </>],["Potential walls",<>
      <ReadingKey legend={[{text:"Below 80",color:"#ffde91"},{text:"80 to under 90",color:"#ff935f"},{text:"90–100",color:"#ff627e"}]}/>
      Dots rank steps across a channel. Drop, width, banks, a flat approach and nearby steps can raise the score. A rock ledge or road can look similar. Check the profile and aerial image before identifying a wall.
    </>]);
    if (editing) sections.push(["Trace a point","Blue shading marks the ground that drains to the selected cell. White follows its route and violet shows a connected depression. Compare the profile along the channel with one across it to distinguish a step from a bank."]);
  }
  return <ReadingGuide {...{title,outline,sections}}><ReadingKey legend={legend}/></ReadingGuide>;
}
