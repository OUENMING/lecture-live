// 在本机的 workerd（Cloudflare 真运行时，经 Miniflare）里跑 test-workerd/*.spec.js：
// 用 wrangler.toml 的全部绑定（6 个 DO、R2、限流、AE），存储每个测试文件隔离，不碰线上任何东西。
// 管的是 node --test 那 400+ 条管不到的：配置 / 导出对不对得上、DO 真存储的往返。跑：npm run test:workerd
import { cloudflareTest } from "@cloudflare/vitest-plugin";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [
    cloudflareTest({
      wrangler: { configPath: "./wrangler.toml" },
      // 测试专用的假管理令牌；线上的是 wrangler secret，不在这里
      miniflare: { bindings: { ADMIN_TOKEN: "test-admin-token", DOC_SERVICE_TOKEN: "test-doc-service-token" } },
    }),
  ],
  test: { include: ["test-workerd/**/*.spec.js"] },
});
