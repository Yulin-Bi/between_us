// Conservative rejection filter, not a guarantee against inferred disclosure.
export function containsPrivateDisclosure(
  publicText: string,
  briefs: unknown,
): boolean {
  if (
    /(?:用户|成员|参与者)\s*[AB甲乙12]|(?:一方|对方|另一方|甲方|乙方).{0,5}(?:说|认为|提到|表示|透露)|[“”「」]|\d/.test(
      publicText,
    )
  )
    return true;
  if (!Array.isArray(briefs)) return false;
  for (const item of briefs) {
    if (!item || typeof item.approved_brief !== "string") continue;
    const brief = item.approved_brief.replace(/\s/g, "");
    const text = publicText.replace(/\s/g, "");
    for (let i = 0; i <= brief.length - 10; i++)
      if (text.includes(brief.slice(i, i + 10))) return true;
  }
  return false;
}
