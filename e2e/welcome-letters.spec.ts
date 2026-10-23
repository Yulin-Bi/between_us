import { test, expect } from "@playwright/test";

/**
 * Run with: VITE_DEMO_MODE=true npx playwright test e2e/welcome-letters.spec.ts
 * The onboarding letter is product copy, not a model-generated review.
 */
for (const scope of ["memo", "emotion"] as const) {
  for (const width of [320, 375, 390, 430]) {
    test(`${scope} welcome letter has its signature inside the bottom-right corner at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 844 });
      await page.goto(`/settings/reviews/${scope}?review=welcome`);

      const sheet = page.locator(".review-postcard.first-letter");
      const signature = sheet.locator(".dc-review-sign");
      const mascot = signature.locator("img.mood-sticker");
      await expect(sheet).toBeVisible();
      await expect(signature).toContainText("你的狗猫");
      await expect(mascot).toBeVisible();
      await expect(mascot).toHaveJSProperty("complete", true);

      const paper = await sheet.boundingBox();
      const sign = await signature.boundingBox();
      expect(paper).not.toBeNull();
      expect(sign).not.toBeNull();
      if (paper && sign) {
        expect(sign.x + sign.width).toBeLessThanOrEqual(paper.x + paper.width);
        expect(sign.x).toBeGreaterThan(paper.x + paper.width / 2);
        expect(sign.y + sign.height).toBeLessThanOrEqual(paper.y + paper.height);
        expect(paper.y + paper.height - (sign.y + sign.height)).toBeLessThan(32);
      }
      const viewportWidth = await page.evaluate(() => window.innerWidth);
      const scrollWidth = await page.evaluate(() => document.documentElement.scrollWidth);
      expect(scrollWidth).toBeLessThanOrEqual(viewportWidth + 1);
    });
  }
}
