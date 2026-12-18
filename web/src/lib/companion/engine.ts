// lib/companion/engine.ts —— Aora 引擎的唯一入口，只具名引入要用的几个（打包时摇掉节日主题等，原型实测核心 ~135 KB gz）。
// 别的文件一律 `await import('./engine.ts')` 懒加载，不许静态引 '@aora-bot/engine'（首屏不等它）。
export { createCharacter, getInkVars, type CharacterController } from '@aora-bot/engine';
