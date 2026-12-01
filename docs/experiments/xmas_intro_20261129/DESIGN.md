# 圣诞开场动画（原型 2026-11-29）

> **现行 = v4（`index.html`，11-29 Owen 第三轮反馈后）**：出场定为「浮现」，夜色默认开（Owen 定）。
> 树：不再用粗笔触涂抹，改成约 270 根枝、每根枝两侧一根根画针叶（深绿 / 中绿 / 受光绿，枝上沿有霜白、针尖沾金粉），树身里再铺 9000 根短针补满，不露黑洞。
> 装饰按参考图 3 换成「金色闪粉」一路：透明切面水晶球、香槟金球、珍珠球、五道珍珠串、欧根纱蝴蝶结（半透明 + 亮边 + 闪粉）、闪粉礼物盒、八角水晶星加长光芒、满屏金色闪粉和十字星。
> 猫（11-29 晚改）：直接用 Owen 给的那张白底奶油斑加菲插画，拆成 5 层放在 `assets/`（身体、尾巴、右耳、左右眼皮；拆图脚本思路：尾巴/耳朵按多边形羽化切出来，眼皮=把眼睛上方那块毛往下挪盖住眼睛）。动画：闭眼睡 → 尾巴慢甩 → 4.9 s 睁开困眼 → 5.75 s 慢眨一次、甩尾 → 6.25 s 抖右耳 → 6.45 s 闭眼，随后淡出。窝在树右侧的针叶里，只露头：猫画完后把这块树再盖回去，只挖一个比头大的洞（朝外的边就是猫自己的轮廓），横穿身体那条边用几根小枝盖住；身体藏起来，尾巴从头右下方的枝下垂出来慢慢甩，根部用小枝盖住。猫和盖回去的树先合成一张再整体淡入淡出。
> 猫「浮在树上」的修法（11-29 调研，合成的标准做法）：压亮度对齐场景明暗（[PHLEARN 2018](https://phlearn.com/tutorial/match-lighting-any-composite/)）；乘一层环境色 + 柔光叠灯光颜色（[Clip Studio Tips 2025](https://tips.clip-studio.com/en-us/articles/11085)、[PhotoshopCAFE](https://photoshopcafe.com/tutorials/color-matching/how-to-match-color-photoshop-composites.htm)）；朝光一侧的轮廓光 light wrap（[Kuehnle 2024](https://whatmakeart.com/courses/time-based-strategies/2024-fall/02-video-selection-tools-and-effects/02-08-background-light-wrap-effect)）；接触影 + 投影 + 环境遮蔽（[ManuMercurial 2022](https://tips.clip-studio.com/en-us/articles/6405)）；前景遮挡。全部在页面加载时对 5 层图做一次，逐帧不额外花钱。
> 藏在树里的小挂件（11-29 Owen 要「不单调、像藏在树里」，全部原创画）：白瓷金边咖啡杯 3 个（带奶泡、热气）、金色闪粉小菠萝 3 个（呼应 Pineapple 品牌）、复古金色小相机 1 个（5.2 s 闪一下）、水晶雪花 2 片（慢转）。每个都有一两根针叶小枝挡住一角。
> 原创小熊（11-29）：奶油色针织、红围巾，在树左边从枝后探出半个脑袋：2.4 s 露耳朵 → 4.3 s 冒头 → 眨眼、歪头。Owen 想挂史迪仔，是迪士尼角色，没画，改成这个。
> 时长（11-29 最后一轮）：挂好后多定格 3 s，总长约 11.6 s；定格时猫再慢眨一次、抖耳、甩尾，小熊往另一边歪头、眨眼，小相机再闪一次。退场改成 ease-in、比进场短（树 1.0 s、整屏 1.2 s、雪 1.3 s），依据 [Material 3](https://m3.material.io/styles/motion/easing-and-duration)、[NN/g 2020](https://www.nngroup.com/articles/animation-duration/)。动画超过 5 s，按 WCAG 2.2.2 给了 Esc 直接跳到退场（[Yale](https://usability.yale.edu/digital-accessibility/accessibility-resources/accessibility-articles/animated-content-and-timing)）；装进软件时同样接 Esc。
> 11-29 夜（Owen 新参考图 8/9/10）：小熊改成毛茸茸（预先画一张毛贴图：5200 根毛顺着往外长，边上的毛探出轮廓）；树干不再从树底伸出来；礼物盒删掉，树下只留暖光、金粉和灯的倒影（参考图 8）；背景加虚焦金色光斑、四分之一的灯会冒十字星芒（参考图 8）；4 只半透明金边蝴蝶 3 s 起飞来停在树上、慢慢扇翅，退场时飞走（参考图 9）。参考图 10 的丝绒红蝴蝶结、植绒雪枝没用，等 Owen 定。
> 小熊 v3（11-29 夜）：照「婴儿图式」重画——头圆而宽、五官偏下、大眼睛间距宽带两个高光、小鼻小嘴、腮红、毛只在轮廓上蓬一圈；奶茶色；左耳丝绒红蝴蝶结；两只小爪子搭在枝上。不再从下往上冒，和挂件一起 2.4 s 轻轻浮现。依据：[Lorenz 婴儿图式综述 Proc B 2024](https://royalsocietypublishing.org/rspb/article/291/2025/20240570/104592/Lorenz-s-classic-baby-schema-a-useful-biological)、[Glocker 2009](https://onlinelibrary.wiley.com/doi/abs/10.1111/j.1439-0310.2008.01603.x)、[Frontiers 2022 眼睛大小](https://www.frontiersin.org/journals/psychology/articles/10.3389/fpsyg.2021.674456/full)、[MuC 2024：大眼和圆形最关键](https://dl.acm.org/doi/10.1145/3670653.3677512)。
> 11-29 夜：小熊整个去掉（Owen 定）；相机改成复古双反（上下两个镜头 + 顶上取景罩），用和香槟金球、小菠萝同一套材质：金色闪粉机身、暗金菱格压花、烟熏玻璃镜头带金圈。
> 定稿前一轮（11-29 夜）：蝴蝶不再飞，和挂件一起 2.5 s 起轻轻浮现、停在树上慢慢开合；景深三层（参考图 8）：背景小光斑（带亮边）→ 树前一圈小颗虚焦金点 → 贴近镜头的几颗大而软的光斑（画在雪之后）。无头 Edge 1440×900、2× 实测每帧中位 16.7 ms（60 fps）。退场时挂件先于树 0.15 s 开始淡、0.75 s 淡完，最后只剩虚掉的树、光带和星。
> UC Davis 元素（11-29 夜定）：Owen 觉得蓝金不高级，蓝色全部撤掉；只留一枚珍珠白底徽章：香槟金边 + 一圈小珍珠 + 金色浮雕小单车（Davis「美国单车之都」），车筐里一枝松针两颗红果。校徽 / logo 是 UC Davis 的注册商标，要 UC Davis 授权（品牌指南写明走 Trademark Licensing），没放。
> 背景四选（11-29 夜，Owen 问透明 / 不透明 / 毛玻璃、星空要不要）：页面加了「透明 / 压暗 / 毛玻璃 / 不透明」和「星空 开 / 关」两组按钮，`?bg=desk&desk=<图片>` 可垫一张模拟桌面。在模拟桌面（白色课件窗 + 深色编辑器 + 彩色壁纸）上对比：透明时金色和雪在白窗上看不见、像贴纸；压暗时后面的字还读得出来，抢注意力；不透明最干净但整个桌面没了，和开课面板「不打断」的做法（whatsnew.py：非模态、不抢焦点）冲突；毛玻璃把桌面虚成一片暗色光晕，正好当景深的远景，且和更新卡片是同一种材质。推荐毛玻璃 + 关星空（星空在虚化桌面上像屏幕上的灰尘，景深已由光斑和雪撑起来）。**Owen 11-29 定：毛玻璃、关星空**（页面默认值已改）。装进软件：毛玻璃用系统 NSVisualEffectView（behindWindow），网页只画深蓝调色那层；WKWebView 用 NSBundle 加载系统 WebKit.framework + objc.lookUpClass 取类，不新增 pyobjc-framework-WebKit 依赖（没 uv 的机器补不了新依赖）。11-29 已在 ClassLive.app 自带的 python 里实测能建出透明 WKWebView。
> 光线重做（11-29 深夜，Owen：「光泽诡异、太 AI、太假」→「太暗，要有个统一光源」）：树、挂件、猫不再自己发光，改成「原色 × 照到的光」：冷色环境光（fill）+ 画面外左上方一盏中性暖光（key，亮暗比约 3:1，依据：动机光 motivated lighting——光要有一个说得通的方向，[StudioBinder](https://www.studiobinder.com/blog/what-is-motivated-lighting-in-film)；2:1–4:1 是自然观感的常用比，[Lighting for Digital Film ch.12](https://milnepublishing.geneseo.edu/lighting-for-digital-film/chapter/chapter-12-three-point-lighting/)）+ 每颗灯一摊按距离衰减的暖光；灯亮之前树是暗的，灯亮起来树才被照亮。去掉灯和球上的十字星芒（星芒要 f/11 以上小光圈，大光斑要大光圈，一张照片里不会都这么明显：[Canon](https://snapshot.asia.canon/en/article/lens-faq-what-are-aperture-blades-how-do-they-influence-my-photos)、[B&H](https://www.bhphotovideo.com/explora/photography/features/bokeh-vs-sunstars)），只留树顶星的短光芒；到处加光晕改成整屏一次低比例泛光（[Jimenez / LearnOpenGL](https://learnopengl.com/Guest-Articles/2022/Phys.-Based-Bloom)）。⚠️ 踩坑：`imageSmoothingQuality = "high"` 设一次就留在 ctx 上，之后所有缩放贴图都变慢，实测 16.7→50 ms/帧；改成 save/restore 后回到 16.7 ms。旧版留在 `v6-glow.html`。
> 12-01（Owen：上升光圈俗 / 猫先亮早退 / 树像贴图）：软件里用的是 `xmas/page/index.html`（本目录 index.html 是 11-29 原型，没跟着改）。① 撤掉螺旋上升的光带和 0.7 s 从下往上扫的金光；星改在灯全亮后 3.5 s 落，落定只散 26 颗慢金粉（原 80 颗像烟花）。② 猫：原来 1.2 s 先于树灯亮起、退场比挂件还早；现在随它身边的灯（2.3 s 起）亮起来才看清，灯没亮时和树一样暗（盖回去的那块树用暗 / 亮两版交叉淡，不再露出一个方块），退场和挂件同一拍。树 + 猫先不透明地合成到一张图再整体淡入淡出 / 虚化。③ 树融进背景：地面从 556 提到贴着枝梢的 512（原来树脚和地面空一截，像悬着）；树下加接触影；树脚往下越来越沉进影里；轮廓一圈针叶染夜色（反向 light wrap）；背后垫一层按树形模糊的渗光（替代一张均匀的大圆光斑）。最下面那只蝴蝶原来停在树外的空气里，挪回树上。无头 Edge 1440×900 2× 每帧中位 16.7 ms。
> 12-01 第二轮（Owen：单车结束时留在屏幕上 / AI 感重）：⚠️ **软件里是 WKWebView，WebKit 的 2D canvas 不支持 `ctx.filter`**（Playwright WebKit 26.4 实测 `'filter' in ctx === false`；以前都在 Edge 里验，看到的和软件里不一样）。后果：猫的 brightness(.7) 没生效（猫脸过亮像贴纸）、尾巴的「影子」画成第二条尾巴、浮现 / 退场的虚化没了。现在全部换成不依赖 filter 的做法：模糊 = 逐级缩小再放大（`blurTo`）、调色 = 加载时像素运算（`adjust`）、剪影 = source-in、压暗 = source-atop 黑。单车留屏：单车浮雕用了 `ctx.shadow*`，WebKit 画带 shadow 的路径不乘 globalAlpha → 改成手画偏移暗线。之后**验收一律用 Playwright WebKit 截图**（`p.webkit.launch()`）。减法：挂球 13→8、蝴蝶结 3→2、小挂件 10→6（去水晶雪花和第三个杯 / 菠萝）、蝴蝶 4→2、珍珠串 5→3、树上闪点 280→约 110 并去掉十字星芒、星光芒 120→42、背景光斑 42→18 且更淡、近景大光斑 9→4、树前金点 26→10、地上金粉 160→70、上升金尘 110→36、泛光 .16→.11。依据：OpenArt 2026-05「6 Visual Clichés」——装饰叠装饰没有留白、到处金色光晕、无动机的背景虚化是最常见的 AI 图特征。WebKit 无头每帧中位 20 ms（改前同为 20 ms），Edge 16.7 ms。
> 12-01 第三轮：加 Owen 在 iPad 上画的小人物（草稿「未命名作品 2」：戴大眼面具、披斗篷的小家伙）。线条保留原笔迹；补全 = 斗篷右边开口处接了一条下摆、轮廓里填奶白、斗篷压暗一档当阴影、下半身环境遮蔽、腮红。内嵌在 `xmas/page/doodles.js`（WebP，同 cats.js 不收 png）。坐在树左边地上，按场景打光（朝树一侧暖亮 + 暖轮廓光、背光侧冷暗、接触影），灯没亮前和树一样暗；5.7 s 眨一次、定格时 8.75 / 9.1 s 连眨两下；和树一起进出。不加贴纸白边（白边 = 贴上去的感觉）。另一张草稿（骷髅面具小狐狸趴在书堆上、圆窗书架）线太细太密，挂件尺寸（约 100 px）下会糊成一团灰，没放。烟花：做了远景版（三朵、小、慢、香槟色、在树后面、定格那几秒），**默认关**，`?fw=on` 或控制条「烟花 开」看；理由：圣诞不是放烟花的场景，满屏烟花和刚做的减法方向相反。WebKit 每帧中位 19 ms、Edge 16.7 ms。
> 12-01 第四轮：大眼小家伙右边那片（原稿右侧拖出的一块，Owen 看不出是什么）去掉，沿身体补一条侧边线收口。骷髅面具小狐狸按 Owen 草稿重新设计成矢量（`xmas/page/fox.js`，原稿不进仓库）：奶白小狐狸趴在三本旧书上（酒红 / 墨绿 / 赭黄，书脊烫金 ▽ △ ◇ ‖ 照草稿），戴长吻兽骨面具（一排小牙、空眼窝），一只尖耳从面具后竖起，从面具下往上看；尾巴从书堆右边垂下；脚边一只玫红小药瓶。线描两遍、细线，接近铅笔手感。坐在树右边地上，树在它左边 → 打光方向和小家伙相反；6.4 / 9.3 s 眨眼，和小家伙错开。
> 12-01 第五轮：Owen 换了新版小人物（大眼面具小猫，头顶趴一只小精灵，带尾巴）。小精灵只画了左耳 → 右耳把左耳沿头中线镜像过去，仍是他的线。眨眼：头顶小精灵和底下大眼交替眨（小 6.2 → 大 6.85 → 小 7.95 → 大 8.45），9.05 两双一起眨一下收尾，避开猫 5.75 / 7.6 的眨眼（Owen 12-01），眼皮颜色就近取（大眼取眼眶里那圈奶白），合眼时画一道弯线。骷髅面具小狐狸 Owen 说不要了，`fox.js` 和书堆整组撤掉。
> 12-01 第六轮：Owen 给了上色版（黑猫、奶白眼圈、粉耳朵，小精灵也是黑的），两版都保留；Owen 定**默认线稿版**，`?kid=color` 看上色版（`DOODLE_SRC.kidColor`）。白底抠掉时外轮廓的抗锯齿像素统一用描边色、只留透明度（按白底反解会出一圈亮点）；小精灵右耳同样镜像补。黑猫在深色背景上靠朝树一侧的暖轮廓光勾出形（强度 .7，线稿版 .55）。眨眼：整只眼（眼圈 + 黑瞳）被身体色盖住，合眼画一道奶白弯线。顺手修：`kidLoad` 的 `im.onerror` 之前被一条行尾注释吞掉，图坏了会让 `Promise.all` 永远不放行、整段动画不播。
> 旧版：`v3-full.html`、`v2-paint.html`、`v1-papercut.html`。下面「风格 / 配色 / 分镜」几节写的是 v1，只作对照。

打开 `index.html` 看。`?t=5.3` 定格某一刻，`?bg=light|desk`、`?mode=clear|dim|frost|solid`、`?stars=off` 切背景 / 遮罩 / 星空。

## 定下来的
- 时长约 11.6 s（原 9 s + 定格 3 s），只在打开软件时播一次；默认放在右下角（Owen 还没定位置）
- 风格：现代民俗剪纸（Modern Folk paper-cut）。Minted 2025：这类投稿 +38%，搜索 +250%
- 彩蛋：橘猫先垂下尾巴，再探头、眨眼、抖耳朵（Owen 选 1）

## 配色（依据 2026 趋势）
| 用途 | 色值 | 依据 |
|---|---|---|
| 树（五层深浅绿） | #24573D – #2F6B4C | 深林绿 / 自然绿（BHG 2025、Designerly 2026） |
| 点缀（挂球、花盆） | #7A1F2B 酒红 | Christmasworld 2026：cream / wine red / burgundy + gold |
| 星、挂钩 | #D9B45A 香槟金 | 同上 |
| 剪纸纹、雪 | #F0EEE9 | Pantone 2026 年度色 Cloud Dancer（11-4201）一类的柔白 |
| 灯 | #FFF1D6 芯 + #FFC877 光晕 | 暖白约 2700K，不用彩虹灯 |
| 小猫 | #E8964A 橘 | 和绿色对比够、可爱；2026 趋势里「动物角色」是主线之一 |

## 分镜
0–1.2 s 雪渐起 → 0.4 花盆 → 0.58–2.2 五层从下往上弹出 → 2.55 挂饰 → 2.85 灯由下往上亮 → 3.35 星落下，3.75 闪光 → 3.9 垂尾巴 → 4.8 探头，5.45 眨眼，5.85 抖耳朵，6.0 再眨眼 → 6.3 猫缩回 → 6.8–7.9 树淡出 → 7.4–9 雪淡完

## 雪的参数
三层：远 120 片（0.8–1.6 px，26–40 px/s）、中 52 片（1.7–2.8 px，48–72 px/s）、近 9 片（4.5–7.5 px，虚边，92–128 px/s），按屏幕面积缩放。
每片各自正弦左右摆，再加两段阵风。晶体雪片最多 2–3 片。每片带一圈很淡的深色晕，浅色壁纸上也看得见。
雪一开始就铺满整个屏幕，然后淡入（不从顶上开始落：远景雪每秒才落 30 px，9 秒落不到底）。

## 装进软件时（还没做）
- 透明、无边框、鼠标穿透的全屏窗口，里面放 WKWebView 加载这个页面（背景透明，去掉控制条）
- 9 s 后关窗；系统开了「减少动态效果」就只显示静态的树然后淡出
- 不用 CAEmitterLayer：粒子发出去之后改不了，做不出每片雪各自摆动（[Apple](https://developer.apple.com/documentation/quartzcore/caemittercell)、[NSHipster](https://nshipster.com/caemitterlayer)）

## 来源
- 趋势：[Christmasworld 2026](https://christmasworld.messefrankfurt.com/frankfurt/en/press/press-releases/christmasworld/glamorous-and-cloud-soft-christmas-trends-for-2026.html) · [Minted 2025](https://www.businesswire.com/news/home/20251125728710/en/) · [Jewel Branding 2026](https://www.jewelbranding.com/general-news/trends-christmas) · [Designerly 2026 色板](https://designerly.com/christmas-color-palettes/)
- 雪：[LightWave 雪参数](https://docs.lightwave3d.com/2026/snow-falling.html) · [Hacking with Swift 三层雪](https://www.hackingwithswift.com/articles/151/how-to-create-a-snow-scene-with-core-animation) · [Journal of Glaciology 雪速](https://www.cambridge.org/core/journals/journal-of-glaciology/article/engineering-properties-of-snow/640B715A5752FE7DFD2C6EA2391AC00C)
- 动画原则（预备 / 跟随）：[Adobe 12 principles](https://www.adobe.com/creativecloud/animation/discover/principles-of-animation.html)
