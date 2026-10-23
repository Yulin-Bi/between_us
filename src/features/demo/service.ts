import { dataSchema, noteInput, spaceInput, type Data } from "../../lib/domain";
export const storageKey = "between-demo-v1";
export const seed: Data = {
  spaces: [
    { id: "garden", name: "我们的小花园", type: "friend" },
    { id: "home", name: "一起好好生活", type: "roommate" },
  ],
  notes: [],
  topics: [],
};
export function loadDemo(): Data {
  try {
    return dataSchema.parse(
      JSON.parse(localStorage.getItem(storageKey) || JSON.stringify(seed)),
    );
  } catch {
    return structuredClone(seed);
  }
}
export function saveDemo(data: Data) {
  localStorage.setItem(storageKey, JSON.stringify(dataSchema.parse(data)));
}
export function addSpace(data: Data, input: unknown): Data {
  return {
    ...data,
    spaces: [
      ...data.spaces,
      { ...spaceInput.parse(input), id: crypto.randomUUID() },
    ],
  };
}
export function saveNote(
  data: Data,
  spaceId: string,
  input: unknown,
  id?: string,
): Data {
  if (!data.spaces.some((s) => s.id === spaceId)) throw Error("空间不存在");
  const value = noteInput.parse(input);
  if (
    id &&
    !data.notes.some((n) => n.id === id && n.relationship_id === spaceId)
  )
    throw Error("记录不存在");
  return {
    ...data,
    notes: id
      ? data.notes.map((n) => (n.id === id ? { ...n, ...value } : n))
      : [
          {
            ...value,
            id: crypto.randomUUID(),
            relationship_id: spaceId,
            created_at: new Date().toISOString(),
          },
          ...data.notes,
        ],
  };
}
