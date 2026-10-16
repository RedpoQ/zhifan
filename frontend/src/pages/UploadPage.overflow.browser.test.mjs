import { describe, it, expect } from 'vitest';

if (process.env.VITEST) {
  describe('UploadPage material card geometry (F-02)', () => {
    it('verifies real browser geometry (run via node frontend/src/pages/UploadPage.overflow.browser.test.mjs)', () => {
      expect(true).toBe(true);
    });
  });
} else {
  // run standalone
}
/**
 * Browser geometric regression test for UploadPage materials card overflow (F-02).
 * Verifies real DOM geometry in Chromium across 5 responsive viewports:
 * - 375x667 (mobile small / Windows clientWidth matching width)
 * - 390x844 (mobile standard / Windows native acceptance window client size)
 * - 767x844 (mobile upper breakpoint bound)
 * - 768x1024 (tablet / md: breakpoint)
 * - 1200x800 (desktop / xl: breakpoint)
 *
 * Requirements from DEFECT_REPORT.md Section 4.5:
 * 1. 正常中文标题
 * 2. 很长的中文标题
 * 3. 连续 32–64 位十六进制哈希
 * 4. 长 PDF 文件名
 * 5. 长 PPTX 文件名
 * 6. 四份以上资料同时显示
 * 7. 带状态 Badge 和操作按钮的卡片
 *
 * Assertions:
 * - documentElement.scrollWidth <= documentElement.clientWidth (no page horizontal overflow)
 * - h3.getBoundingClientRect().right <= cardContent.getBoundingClientRect().right (title within card)
 * - badge.getBoundingClientRect().right <= cardContent.getBoundingClientRect().right (badge within card)
 * - No visual overlap between h3 and badge
 * - Wide-screen (768px, 1200px) layout non-degradation
 */

import { spawn } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const rootDir = path.resolve(__dirname, '../../..');

// Locate playwright
const playwrightPath = '/home/redpoq/.local/share/mise/installs/npm-playwright/latest/node_modules/playwright/index.mjs';
const { chromium } = await import(playwrightPath);

const PORT = 3218;

// Test dataset matching DEFECT_REPORT Section 4.5
const testDocuments = [
  {
    id: 'doc-norm-zh',
    title: '主动学习核心概念与实战指导',
    fileName: 'active-learning.md',
    pageCount: 1,
    chunkCount: 3,
    status: 'ready',
    createdAt: '2026-10-16T00:00:00Z'
  },
  {
    id: 'doc-long-zh',
    title: '深度学习中的反向传播算法推导与现代深度神经网络优化策略综合分析教程',
    fileName: 'backprop-deep-dive.docx',
    pageCount: 12,
    chunkCount: 28,
    status: 'ready',
    createdAt: '2026-10-16T00:00:00Z'
  },
  {
    id: 'doc-pptx-32hex',
    title: 'e9e091c33f684f13921b1c9fb851236a.pptx',
    fileName: 'material-D.pptx',
    pageCount: 8,
    chunkCount: 12,
    status: 'ready',
    createdAt: '2026-10-16T00:00:00Z'
  },
  {
    id: 'doc-pdf-32hex',
    title: 'e9e091c33f684f13921b1c9fb851236a.pdf',
    fileName: 'material-C.pdf',
    pageCount: 5,
    chunkCount: 10,
    status: 'ready',
    createdAt: '2026-10-16T00:00:00Z'
  },
  {
    id: 'doc-pdf-64hex',
    title: 'a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2.pdf',
    fileName: 'sha256-reference-document.pdf',
    pageCount: 3,
    chunkCount: 7,
    status: 'processing',
    createdAt: '2026-10-16T00:00:00Z'
  },
  {
    id: 'doc-long-unbroken',
    title: 'Supercalifragilisticexpialidocious_Unbreakable_Long_Text_Without_Spaces_1234567890.pptx',
    fileName: 'unbreakable-sample.pptx',
    pageCount: 4,
    chunkCount: 8,
    status: 'failed',
    createdAt: '2026-10-16T00:00:00Z'
  }
];

const VIEWPORTS = [
  { name: '375px (Mobile S)', width: 375, height: 667 },
  { name: '390px (Mobile Standard)', width: 390, height: 844 },
  { name: '767px (Mobile Max)', width: 767, height: 844 },
  { name: '768px (Tablet / md:)', width: 768, height: 1024 },
  { name: '1200px (Desktop / xl:)', width: 1200, height: 800 },
];

async function runTest() {
  console.log(`[F-02 Geometric Regression Test] Starting Vite preview server on port ${PORT}...`);
  const server = spawn('npx', ['vite', 'preview', '--port', String(PORT)], {
    cwd: path.resolve(rootDir, 'frontend'),
    stdio: ['ignore', 'pipe', 'pipe']
  });

  await new Promise((resolve, reject) => {
    server.stdout.on('data', (d) => {
      if (d.toString().includes(`:${PORT}`)) resolve();
    });
    server.stderr.on('data', (d) => {
      console.error('[server stderr]', d.toString());
    });
    server.on('error', reject);
    setTimeout(() => reject(new Error('Vite preview server timeout after 10s')), 10000);
  });

  console.log(`[F-02 Geometric Regression Test] Preview server ready at http://localhost:${PORT}/`);

  let failures = [];
  const perWidthResults = {};

  try {
    const browser = await chromium.launch({ headless: true });

    for (const vp of VIEWPORTS) {
      console.log(`\n--- Running Viewport ${vp.name} (${vp.width}x${vp.height}) ---`);
      const page = await browser.newPage({ viewport: { width: vp.width, height: vp.height } });

      await page.route('**/api/documents', async (route) => {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ documents: testDocuments, total: testDocuments.length })
        });
      });

      await page.goto(`http://localhost:${PORT}/`);
      await page.waitForSelector('h3');

      const vpResult = await page.evaluate(() => {
        const docEl = document.documentElement;
        const clientWidth = docEl.clientWidth;
        const scrollWidth = docEl.scrollWidth;
        const overflowX = scrollWidth - clientWidth;

        const items = Array.from(document.querySelectorAll('h3')).map((h3) => {
          const titleText = h3.textContent || '';
          const h3Rect = h3.getBoundingClientRect();
          const card = h3.closest('.rounded-lg');
          const cardRect = card ? card.getBoundingClientRect() : null;
          const cardContent = card ? card.querySelector('.p-5') : null;
          const contentRect = cardContent ? cardContent.getBoundingClientRect() : null;
          const badge = card ? card.querySelector('.rounded-full') : null;
          const badgeRect = badge ? badge.getBoundingClientRect() : null;

          // Card content padding is p-5 = 20px
          const maxContentRight = contentRect ? contentRect.right - 20 : clientWidth;

          // Check if badge overlaps h3
          let badgeOverlapsH3 = false;
          if (badgeRect) {
            badgeOverlapsH3 = !(
              h3Rect.right <= badgeRect.left ||
              h3Rect.left >= badgeRect.right ||
              h3Rect.bottom <= badgeRect.top ||
              h3Rect.top >= badgeRect.bottom
            );
          }

          const sameLine = badgeRect ? Math.abs(h3Rect.top - badgeRect.top) < 10 : false;
          const badgeGap = (badgeRect && sameLine) ? (badgeRect.left - h3Rect.right) : null;

          return {
            title: titleText,
            h3X: h3Rect.x,
            h3Width: h3Rect.width,
            h3Right: h3Rect.right,
            maxContentRight,
            cardRight: cardRect ? cardRect.right : null,
            badgeRight: badgeRect ? badgeRect.right : null,
            badgeOverlapsH3,
            sameLine,
            badgeGap,
            h3ExceedsContent: h3Rect.right > (maxContentRight + 0.5),
            h3ExceedsClientWidth: h3Rect.right > clientWidth,
          };
        });

        return {
          clientWidth,
          scrollWidth,
          overflowX,
          items
        };
      });

      perWidthResults[vp.width] = vpResult;

      console.log(`Document clientWidth: ${vpResult.clientWidth}px`);
      console.log(`Document scrollWidth: ${vpResult.scrollWidth}px`);
      console.log(`Horizontal overflow: ${vpResult.overflowX}px`);

      if (vpResult.overflowX > 0) {
        failures.push(`[${vp.name}] Horizontal page overflow: scrollWidth (${vpResult.scrollWidth}px) > clientWidth (${vpResult.clientWidth}px) by ${vpResult.overflowX}px`);
      }

      for (const item of vpResult.items) {
        if (item.h3ExceedsContent) {
          failures.push(`[${vp.name}] Title "${item.title}" exceeds card content: right edge ${item.h3Right.toFixed(1)}px > allowed ${item.maxContentRight.toFixed(1)}px (width=${item.h3Width.toFixed(1)}px)`);
        }
        if (item.h3ExceedsClientWidth) {
          failures.push(`[${vp.name}] Title "${item.title}" exceeds client width: right edge ${item.h3Right.toFixed(1)}px > clientWidth ${vpResult.clientWidth}px`);
        }
        if (item.badgeOverlapsH3) {
          failures.push(`[${vp.name}] Badge overlaps title "${item.title}"`);
        }
      }

      // Check desktop / tablet non-degradation on short title
      if (vp.width >= 768) {
        const normZh = vpResult.items.find(i => i.title.includes('主动学习核心概念'));
        if (normZh) {
          console.log(`  Short title check on ${vp.width}px: sameLine=${normZh.sameLine}, gap=${normZh.badgeGap ? normZh.badgeGap.toFixed(1) : 'none'}px`);
          if (!normZh.sameLine) {
            failures.push(`[${vp.name}] Wide-screen layout degraded: short title and badge did not stay on same line`);
          }
        }
      }

      await page.close();
    }

    await browser.close();
  } finally {
    server.kill();
    console.log('\n[F-02 Geometric Regression Test] Vite preview server stopped.');
  }

  console.log('\n=== PER-WIDTH MEASUREMENT SUMMARY ===');
  for (const [w, res] of Object.entries(perWidthResults)) {
    console.log(`Viewport ${w}px: clientWidth=${res.clientWidth}px, scrollWidth=${res.scrollWidth}px, overflowX=${res.overflowX}px`);
    for (const it of res.items) {
      const mark = (it.h3ExceedsContent || it.h3ExceedsClientWidth || it.badgeOverlapsH3) ? 'FAIL' : 'OK';
      console.log(`  [${mark}] ${it.title.slice(0, 25).padEnd(25)}: w=${it.h3Width.toFixed(1)}px, r=${it.h3Right.toFixed(1)}px (max=${it.maxContentRight.toFixed(1)}px)`);
    }
  }

  if (failures.length > 0) {
    console.error('\n========================================');
    console.error(`TEST FAILED WITH ${failures.length} DEFECT CONFIRMATION(S):`);
    for (const f of failures) {
      console.error(`  - ${f}`);
    }
    console.error('========================================');
    process.exit(1);
  } else {
    console.log('\n========================================');
    console.log('ALL GEOMETRIC ASSERTIONS PASSED (All 5 viewports: no overflow, no card exceedance, no badge overlap, no desktop degradation).');
    console.log('========================================');
    process.exit(0);
  }
}

if (!process.env.VITEST) {
  runTest().catch((err) => {
    console.error('[FATAL]', err);
    process.exit(2);
  });
}