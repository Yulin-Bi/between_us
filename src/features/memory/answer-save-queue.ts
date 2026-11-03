import type { PersonalMemory, PreferenceAnswers } from "../../lib/memory/types";

/** Keep optimistic navigation independent of writes, but serialize versioned saves. */
export class AnswerSaveQueue {
  private tail: Promise<unknown> = Promise.resolve();
  private failed = false;
  constructor(
    private version: number,
    private write: (
      answers: PreferenceAnswers,
      version: number,
      complete: boolean,
    ) => Promise<PersonalMemory>,
  ) {}
  save(answers: PreferenceAnswers, complete: boolean, retry = false) {
    const snapshot = { ...answers };
    const job = this.tail.then(async () => {
      if (retry) this.failed = false;
      if (this.failed) throw Error("有尚未保存的答案，请重试保存。");
      try {
        const result = await this.write(snapshot, this.version, complete);
        this.version = result.version;
        return result;
      } catch (error) {
        this.failed = true;
        throw error;
      }
    });
    this.tail = job.catch(() => undefined);
    return job;
  }
}
