import { products, reading } from "./lidar.js";
import { fogTypes } from "./fog.js";
import { scaleSpec } from "./result-scale.js";

// Keep the interpretation of a quantity separate from its current colour limits.
export const terrainReadings = {
  shade: [
    "Light and shadow bring out terraces, banks and small breaks in slope.",
    "The viewer lights the bare ground from four directions in the west and north. Cream faces catch more of this simulated light. Charcoal faces catch less. The scale runs from 0 to 100.",
    "Follow a light strip beside a dark one, then check the ground profile across it. Either strip can be high on a ridge or low in a valley. Brightness alone tells you neither height nor hours of sunshine.",
  ],
  height: [
    "Each value is the ground elevation in metres above sea level.",
    "Dark blue marks the lower end of the displayed range. Green, ochre and cream mark progressively higher ground. The standard range depends on the survey you focus on.",
    "Compare two nearby readings. A fall from 851 to 849 metres gives a two-metre drop. For a small step on a long hillside, switch to Local relief. The half-metre spacing tells you how far apart the samples are. Vertical accuracy is a separate question.",
  ],
  relief: [
    "Look for ground that sits below or above the local hillside. A low strip can drain freely downhill.",
    "The viewer subtracts a smoothed ground surface from the measured height. Nearby heights have more influence, with a smoothing scale of 5 m. Ground at 850 m against a local surface of 850.7 m reads −0.7 m.",
    "Follow the hollow in Contributing area to see whether runoff converges there. Then check Depression depth. A channel can sit well below its banks and still have zero depth to spill because it has an open exit.",
  ],
  slope: [
    "The angle shows how steeply the ground rises or falls at each cell.",
    "Deep green marks gentle slopes. Gold and red mark increasingly steep ground. A horizontal surface measures 0°. At 45° the ground rises one metre for each horizontal metre in the steepest direction.",
    "A narrow steep band beside a flat bench can mark a terrace, road cut or bank. Check a profile across it. Use Flow direction to find the modelled downhill route.",
  ],
  curvature: [
    "Look for bends in the hillside, including the upper and lower edges of a bank.",
    "The viewer smooths heights at a 1 m scale, then compares each cell with its neighbours in two directions. Positive values indicate a hollow on balance. Negative values indicate a crest. The unit is inverse metres.",
    "A change from negative to positive across a slope can mark a lip and its foot. An evenly tilted surface can read near zero even on steep ground. Use Local relief to measure a height difference.",
  ],
  area: [
    "Pale lines show where runoff from a large area could converge.",
    "Each half-metre cell adds 0.25 m² to its downhill route. A reading of 1,000 m² represents 4,000 cells including this one. Dark ground contributes little. Cyan to pale ground receives progressively more drainage area.",
    "The scale is logarithmic. Each tenfold increase takes equal colour space. The value describes land area, so rainfall, infiltration and water volume remain unknown. Amber paths warn that the real catchment may extend farther.",
  ],
  flow: [
    "Each colour tells you which neighbouring cell receives the next step of modelled runoff.",
    "Read the compass with grid north at the top, even if the 3D camera turns. For example, SE means the next step goes one cell south and one east. Outlet marks the end of a route in this grid.",
    "The model temporarily fills hollows to their spill level, chooses a steep downhill neighbour and routes across flats. A route can therefore cross a dry hollow. Hide Runoff paths to see each direction underneath.",
  ],
  depth: [
    "Find hollows where water would have to rise before it could spill out.",
    "Subtracting ground height from the filled surface gives a vertical distance. On the standard scale, dark slate is zero. Blue through pale cyan marks increasing depth. A value of 0.3 m places the spill surface 30 cm above that cell.",
    "This is potential storage geometry. Rainfall, soil losses and hidden drains determine whether water stays. Check the lowest rim, the inlet and the survey boundary before interpreting a pool.",
  ],
};

const fogRules = {
  all: "A positive result from any test counts the hour once. Ruling out fog requires all three tests to be usable. The separate fog types can overlap, so their percentages can add up to more than this map.",
  radiation: "Look for sheltered hollows. The test requires weak sunlight, at most half the sky clouded and wind up to 3 m/s. Cold-air pooling lets the air start a little farther from its dew point.",
  advection: "Look for corridors of moist air. The test needs cooling since the previous hour, at least 30% low cloud and wind of 2–10 m/s. Cooling in place can produce a similar signal.",
  orographic: "Compare the two sides of a ridge. The test needs moist air, at least 20% low cloud and enough uphill wind to lift the air. A high summit alone need not qualify.",
};

export function localReading({kind,mode,run,observed,setting}) {
  const {domain:[lo,hi],style}=scaleSpec(kind,mode,run || {},observed,setting);
  const sections=[];
  let title, outline, legend;
  if (kind==="fog") {
    [title,outline]=fogTypes[mode];
    sections.push(["Read the colour",run?.hours===1
      ? "At this single hour, dark blue means the test failed and mint means it passed. A percentage for the whole region describes the share of usable cells that passed."
      : "Dark blue to mint means fewer to more favourable hours at a cell. A value of 10% means 10 out of every 100 usable hours across the saved run. It gives neither event counts nor fog thickness."],
    ["What counts",fogRules[mode]],
    ["Check the evidence","The model adjusts hourly weather on a 5.5 km grid to local terrain. The finer grid adds terrain detail. Actual visibility and water caught by plants remain unknown. Compare the same dates and check coverage and extrapolation."]);
  } else {
    title=products[mode][0];
    const [summary,method,check]=terrainReadings[mode];
    outline=summary;
    if (mode==="relief" || mode==="curvature") {
      const relief=mode==="relief", mid=(lo+hi)/2;
      const palette=products[mode][4];
      const colours=relief ? ["Blue","Cream","Brown"] : ["Brown","Cream","Teal"];
      const format=v=>reading(mode,v,Math.min(12,Math.max(2,2-Math.floor(Math.log10(hi-lo)))));
      legend=[lo,mid,hi].map((v,i)=>({text:colours[i]+" · "+format(v),color:palette[i*(palette.length-1)/2]}));
      sections.push(["Read the colour",mid===0
        ? (relief ? "Blue lies below the local surface and brown above it. Cream follows the hillside, even on a steep slope." : "Brown marks crests and teal marks hollows. Cream indicates little net bending.")
        : "These limits shift cream away from zero. Use equal negative and positive limits to centre it on zero. "+
          (relief ? "Negative readings mark lower ground and positive ones higher ground relative to the hillside." :
          "Negative readings indicate crests and positive ones hollows.")]);
    }
    sections.push(["What it measures",method],["What to check",check]);
  }
  if (mode!=="flow" && run && run.hours!==1) {
    sections.push(["Scale", (style==="local" && observed && observed[0]<observed[1]
      ? "The focused region sets the colour limits. They can change when you focus on another region. "
      : style==="custom" ? "The two limits you chose stay fixed. " : "")+
      "Values beyond the limits keep the end colours. Use the same limits for comparisons. Changing the scale leaves measured values unchanged."]);
  }
  return {title,outline,sections,legend};
}
