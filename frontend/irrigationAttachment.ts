import type {Community, CommunityPlant} from './types.ts';
import {PHASES, PARAMETERS, type Phase} from './communityPlan.ts';

export const IRRIGATION_FOOTER_HEIGHT = 40;
export type IrrigationState = 'configured' | 'partial' | 'unconfigured' | 'not-applicable';
export const irrigationStateLabel: Record<IrrigationState, string> = {
  configured: 'Configured', partial: 'Partially configured',
  unconfigured: 'Not configured', 'not-applicable': 'Not applicable',
};
const shortPhase = ['N', 'Set', 'Sum', 'Sup'];
export type IrrigationAttachment = {
  communityId: string; plantId: string; state: IrrigationState; label: string;
  phases: {id: Phase; label: string; shortLabel: string; state: IrrigationState; amount: string}[];
};

/** Saved decisions only: an absent dose is unknown, while an inactive phase keeps its history. */
export function irrigationAttachment(communityId: string, plant: CommunityPlant): IrrigationAttachment {
  const phases = PHASES.map(([id, label], index) => {
    const stage = plant.irrigation[id];
    let state: IrrigationState = 'unconfigured', amount = '—';
    if (stage?.status === 'not-applicable') {state = 'not-applicable'; amount = 'N/A';}
    else if (stage?.status === 'configured') {
      const dose = stage.fields.amount?.value;
      if (dose !== null && dose !== undefined) {
        if (typeof dose !== 'number' || !Number.isFinite(dose) || dose < 0)
          throw new Error(`Invalid saved irrigation dose for ${communityId}/${plant.topic_id}/${id}. Review the saved plan.`);
        amount = String(dose);
      }
      state = PARAMETERS.every(field => {
        const value = stage.fields[field]?.value;
        return field === 'amount' ? value !== null && value !== undefined : typeof value === 'string' && !!value.trim();
      }) ? 'configured' : 'partial';
    }
    return {id, label, shortLabel: shortPhase[index], state, amount};
  });
  const state: IrrigationState = phases.every(p => p.state === 'not-applicable') ? 'not-applicable'
    : phases.every(p => p.state === 'unconfigured') ? 'unconfigured'
    : phases.every(p => p.state === 'configured' || p.state === 'not-applicable') ? 'configured' : 'partial';
  return {communityId, plantId: plant.topic_id, state, label: irrigationStateLabel[state], phases};
}

export function initialCommunityPlant(community: Community, plantId?: string): CommunityPlant | null {
  if (plantId === undefined) return community.plants[0] || null;
  const plant = community.plants.find(p => p.topic_id === plantId);
  if (!plant) throw new Error(`Plant ${plantId} is unavailable in community ${community.id}. Refresh and select an existing member.`);
  return plant;
}
