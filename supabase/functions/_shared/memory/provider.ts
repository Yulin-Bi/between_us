import type {
  ChatLease,
  ReviewLease,
  ChatMemoryContext,
  ReviewMemoryContext,
} from "./types.ts";

// Lease-bound API, never a client-supplied arbitrary owner recall endpoint.
// Extraction, cross-person use and mutations are deferred to P3/P4.
export interface MemoryProvider {
  chat(lease: ChatLease): Promise<ChatMemoryContext>;
  review(lease: ReviewLease): Promise<ReviewMemoryContext>;
}
