# 上课页 / 课后页快照对照（重构用）

判「拆完长得一模一样」：逐元素记结构 + 37 个计算样式 + 焦点落在哪，27 个状态：上课页 22 个（含拦截接口伪造的实时总结 / 一些事儿 / 课前回顾、分段控件的左右键）、课后页 5 个（只在服务器上的那节，会话 / 逐句 / 笔记三个接口伪造）。

```sh
# 1. 两个 dev server：改前（另开一个 origin/main 的 worktree）和改后
npx vite dev --port 5402   # 改前
npx vite dev --port 5401   # 改后
# 2. 各拍一份，再比（0 = 一样；文字节点 / 属性顺序 / 计时 / keyframes 哈希已归一化）
node scripts/class-snapshot/snap.mjs http://localhost:5402 /tmp/base
node scripts/class-snapshot/snap.mjs http://localhost:5401 /tmp/new
python3 scripts/class-snapshot/cmp.py /tmp/base.json /tmp/new.json
# 只拍几个：第三个参数给用例名前缀，逗号分隔
node scripts/class-snapshot/snap.mjs http://localhost:5401 /tmp/new after-,demo-segkey
```
puppeteer 借的是全局 `@mermaid-js/mermaid-cli` 里那份（同 `e2e-live.mjs`）。不碰真服务器：`/v1/*` 全被拦下。
