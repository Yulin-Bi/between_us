// Writes outlive a tab or route change. Serialize only the same user's row.
const writes = new Map<string, Promise<boolean>>();

export function enqueueAgreementWrite(
  key: string,
  write: () => Promise<void>,
  settle: (failed: boolean) => Promise<void>,
) {
  const previous = writes.get(key);
  const run = async (): Promise<boolean> => {
    let success = true;
    try {
      if (previous) await previous;
      await write();
    } catch {
      success = false;
    }
    if (writes.get(key) === task) {
      try {
        await settle(!success);
      } catch {
        success = false;
      } finally {
        if (writes.get(key) === task) writes.delete(key);
      }
    }
    return success;
  };
  const task = Promise.resolve().then(run);
  writes.set(key, task);
  return task;
}
