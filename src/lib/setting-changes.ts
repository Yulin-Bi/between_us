export type SettingSnapshot = Map<
  string,
  { enabled: boolean; version: number }
>;

// Compare against what the person actually saw when opening the dialog.
// Background refetches must not make an old choice look like a fresh edit.
export function changedSpaces(
  baseline: SettingSnapshot,
  selected: Set<string>,
) {
  return [...baseline].flatMap(([relationship_id, before]) => {
    const enabled = selected.has(relationship_id);
    return enabled === before.enabled
      ? []
      : [
          {
            relationship_id,
            enabled,
            expected_version: before.version,
          },
        ];
  });
}

export function settingsError(error: unknown) {
  return (error as { message?: string } | null)?.message === "SETTINGS_CONFLICT"
    ? "设置已在其他设备更改，请核对最新状态后重试。"
    : "保存失败，请重试。";
}
