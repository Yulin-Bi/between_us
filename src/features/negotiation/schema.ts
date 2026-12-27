import { z } from "zod";

export const topicSchema = z.object({
  id: z.uuid(),
  relationship_id: z.uuid(),
  created_by: z.uuid(),
  topic: z.string(),
  status: z.enum([
    "INVITED",
    "COLLECTING",
    "READY",
    "GENERATING",
    "PROPOSAL_PENDING",
    "AGREED",
    "CANCELLED",
    "DECLINED",
    "EXPIRED",
    "FAILED",
  ]),
  current_version: z.number(),
  expires_at: z.string(),
  created_at: z.string(),
});

const proposalSchema = z.object({
  id: z.uuid(),
  version: z.number(),
  title: z.string(),
  description: z.string(),
  rationale_public: z.string(),
  tasks_json: z.array(z.object({ title: z.string() })),
  status: z.enum(["pending", "agreed", "invalidated"]),
});

export const negotiationDetailSchema = z.object({
  n: topicSchema.extend({
    retry_required: z.boolean(),
    attempt_count: z.number().int().nonnegative(),
    shareable: z.boolean(),
  }),
  c: z
    .object({
      private_draft: z.string(),
      approved_at: z.string().nullable(),
      revoked_at: z.string().nullable(),
      consent_version: z.number().nullable(),
      share_with_peer: z.boolean(),
      share_original: z.boolean().optional(),
      brief_revision: z.uuid(),
    })
    .nullable(),
  proposals: z.array(proposalSchema),
  contributionVersions: z.array(
    z.object({
      version: z.number(),
      brief: z.string(),
      original_brief: z.string().nullish(),
      created_at: z.string(),
    }),
  ),
  votes: z.array(
    z.object({
      proposal_id: z.uuid(),
      user_id: z.uuid(),
      decision: z.enum(["accept", "reject", "revise"]),
    }),
  ),
  peerBrief: z
    .object({
      peerName: z.string().default("对方"),
      hasSubmitted: z.boolean().default(false),
      shared: z.boolean().default(false),
      brief: z.string().nullable().default(null),
    })
    .default({
      peerName: "对方",
      hasSubmitted: false,
      shared: false,
      brief: null,
    }),
});

export type ContributionVersion = z.infer<
  typeof negotiationDetailSchema
>["contributionVersions"][number];

export function currentProposalOf(
  detail: z.infer<typeof negotiationDetailSchema>,
) {
  return detail.proposals.find(
    (p) => p.version === detail.n.current_version && p.status !== "invalidated",
  );
}
