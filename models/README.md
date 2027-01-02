# LAN 设备模型

`models/` 中的 `.blend` 是可编辑工程，保留原始零件、材质、灯光、相机和隐藏切削体。浏览器使用 `web/assets/models/` 中的同名 GLB 和透明 RGBA PNG。`manifest.json` 共列出 **18 组**可用资源（当前演示清单使用 `asus-tianxuan-5-pro` 作为笔记本、`asus-vivobook-2in1` 作为 `mint` 旁路由网关宿主机、`xiaomi-be3600` 作为主路由；`thinkpad-t460`、`nighthawk-ac1900` 以及 `server`、`relay`、`unknown` 三种中性角色造型均保留可选）。`HERO_VIEWS` 中的 9 款重点视角机型（`xiaomi-be3600`、`mac-mini-m4`、`mac-mini-2018`、`nighthawk-ac1900`、`iphone-15-pro`、`galaxy-s24-ultra`、`focus-g`、`asus-tianxuan-5-pro`、`asus-vivobook-2in1`）为 480 × 480；两款新增华硕机型仍严格控制在默认 10,000 三角面预算内。

GLB 的长度单位为米，底面包围盒中心在原点。Blender 中 Z 向上、−Y 朝前，GLB 中 +Y 向上、+Z 朝前。每个文件含一个静态对象，按材质合并零件，采用 glTF 金属度与粗糙度材质，附可选清漆扩展。相机、灯光、外部贴图和压缩解码器均不进入交付文件。前端可以按包围盒等比缩放。两款手机的 PNG 采用背侧视角，其余三款以正面与侧面为主。`studio()` 的通用默认视角和参数保留，`HERO_VIEWS` 单独指定上述 7 款视角（`focus-g` 采用左侧 3/4 视角以展示透明亚克力窗；`verify.py` 中 `focus-g` 三角面预算单独设为 12,500，其余按原规则校验）。

## 本地再生

在 LAN 项目根目录运行。并行制作期间请传入要更新的型号。加 `--glb-only` 可先更新工程和 GLB。

```sh
BLENDER=/Applications/Blender.app/Contents/MacOS/Blender
"$BLENDER" --background --factory-startup --python-exit-code 1 --python models/build.py -- xiaomi-be3600
"$BLENDER" --background --factory-startup --python-exit-code 1 --python models/build.py
"$BLENDER" --background --factory-startup --python-exit-code 1 --python models/verify.py
"$BLENDER" --background --factory-startup --python-exit-code 1 --python models/review.py
```

`verify.py` 在独立进程打开 `.blend`、筛查零件接合、解析 GLB 坐标，再清空场景复导，并比较网格、材质、PNG 通道与留边。`review.py` 默认只看返工五款，在 `models/` 内生成独立 `.review-*` 目录，包含 100 和 160 px 缩略图、固定机位的三档补光、640 px 正反或低机位渲染。

## 参考与运用

先对照项目现有 Commons 照片及下列厂商图。照片只用于观察，不进入交付文件。尺寸以毫米建模，按钮、镜圈及部分接口为显示效果做了适量加粗。屏幕图形和全部几何由本地 Python 脚本制作。[设备素材清单](../docs/设备素材清单.md)

| 机型 | 对照的特征与来源 |
| --- | --- |
| 华硕天选 5 Pro (`asus-tianxuan-5-pro`) | 本机参考图仅用于本地观察，未入库/未上传。突出金属灰 A 面、圆形浮雕徽标与四角斜刻线、顶部凸起摄像头、双铰链与中部 X 指示、尾部与侧后排风鳍片、全尺寸带数字小键区键盘、青色 WASD 及双区青色背光；屏幕采用纯顶点色自制抽象青色几何图案，无复制壁纸或子型号/系统版本杜撰。 |
| 华硕无畏二合一 (`asus-vivobook-2in1`) | 本机参考图仅用于本地观察，未入库/未上传。突出 13.3 英寸 16:9 薄屏平板本体、窄边框、可拆超薄键盘与宽扁触控板、磁吸连接脊与接缝区分平板和键盘；未知背面按无标示意支架设计（展开落地支撑 + 双金属铰链 + 极简后摄），屏幕为自制翡翠绿抽象渐变与简洁 Mint 几何徽标，无子型号或系统版本杜撰。 |
| Xiaomi 路由器 BE3600 | 约 210 × 41 × 220 mm 直立银白机身、四根直立细竖纹扁天线、右端天线 `Wi-Fi 7` 竖向浮雕、正面 `xiaomi` 字样与下部中央青色指示灯条、背部倾角散热孔阵与内凹接口舱（接口与固件标签以现场采集为准）。 |
| Nighthawk R7000 | 按官方 285 × 184.5 mm 的平面尺寸建低斜飞翼，观察前缘白光/按键、双侧散热格、折轴扁天线，按手册后视图核对四 LAN、黄 WAN、USB 2.0、开关和 DC。前部独立蓝舌 USB 3.0。 [官方支持](https://www.netgear.com/support/product/r7000/) · [产品图与尺寸，第 1、8 页](https://www.netgear.com/images/datasheet/networking/wifirouter/R7000.pdf) · [手册，第 11、14 页](https://www.downloads.netgear.com/files/GDC/R7000/R7000_UM.pdf) |
| iPhone 15 Pro | 70.6 × 146.6 × 8.25 mm 的自然钛机身，暖浅磨砂玻璃、圆角方岛、三角镜头、闪光灯和 LiDAR，辅以 Dynamic Island、独立 Action 键和 USB‑C。 [Apple 技规及正背图](https://support.apple.com/en-us/111829) |
| Galaxy S24 Ultra | 79 × 162.3 × 8.6 mm，方正轮廓和钛灰背板，三大两小镜头独立成环，包含方形长焦内孔、边键和底部 S Pen 槽。正面用独立原创配色和居中打孔，与 iPhone 的药丸形开孔区分。 [Samsung Mobile Press 官方图和规格](https://www.samsungmobilepress.com/media-assets/galaxy-s24-ultra?tab=specs) |
| Mac mini M4 | 127 × 127 × 50 mm，银色紧凑机身。正面竖向双 USB‑C、状态灯和独立圆耳机孔。背面电源、网口、HDMI、三竖向 Thunderbolt，底部黑色圆座和放射状通风层。 [Apple 2024 型号正反面图](https://cdsassets.apple.com/live/7WUAS350/images/mac-mini/mac-mini-2024.png) · [Apple 型号对照](https://support.apple.com/en-us/102852) |
| Mac mini 2018 | 197 × 197 × 36 mm，深空灰宽扁机身和极简前灯。后部黑色整幅 I/O 区，含电源、网口、4 个 Thunderbolt 3、HDMI、2 个 USB‑A、音频孔及长条排风槽。 [Apple 2018 型号正反面图](https://cdsassets.apple.com/live/7WUAS350/images/mac-mini/mac-mini-2018.png) · [Apple 2018 技规](https://support.apple.com/en-us/111912) |

- 先确定尺寸和投影轮廓，再加切深、边框、接口触点、受光倒角和加权法线。用低机位照检查修正后的 M4 接口。 [Hard-surface modeling](https://raw.githubusercontent.com/el4cteo/blender-skills/main/skills/blender-hardsurface-modeling/SKILL.md)
- 金属、涂层塑料、光学表面和橡胶用不同粗糙度与反射。喷砂和蚀刻的细微凹凸在 Blender 工程及离线 PNG 中保留，GLB 用可移植的 PBR 参数表现材质。手机原创壁纸使用网格顶点色，无需贴图文件。 [PBR materials](https://raw.githubusercontent.com/el4cteo/blender-skills/main/skills/blender-pbr-materials/SKILL.md) · [PBR values](https://raw.githubusercontent.com/el4cteo/blender-skills/main/skills/blender-pbr-materials/references/pbr-values.md)
- 使用侧上方大软箱、弱补光和背侧轮廓条。固定相机、曝光、采样和背景，对比补光系数 0.25、0.40、0.56，采用中档。 [Lighting and look development](https://raw.githubusercontent.com/el4cteo/blender-skills/main/skills/blender-lighting-lookdev/SKILL.md)
- 将可编辑工程与导出网格分开。在独立 Blender 5.3.0 会话复导，比较顶点、原点、朝向、三角面和材质。项目内置 Three.js `GLTFLoader` 也已离线通过解析。 [Export pipelines](https://raw.githubusercontent.com/el4cteo/blender-skills/main/skills/blender-export-pipelines/SKILL.md) · [Godot and Web](https://raw.githubusercontent.com/el4cteo/blender-skills/main/skills/blender-export-pipelines/references/godot-web.md) · [Verify delivery](https://raw.githubusercontent.com/el4cteo/blender-skills/main/skills/blender-export-pipelines/references/verify-delivery.md)
- 以 0.17 mm 的相交与邻接筛查检查零件，修正 R7000 侧网与机身接合。用开口镜圈避免盖住手机的光学层，修正 M4 后面板孔间平面的反光。100 和 160 px 缩略图能区分五款机型，按钮、端口触点、闪光灯与 LiDAR 在近看视角辨认。 [Asset QA](https://raw.githubusercontent.com/el4cteo/blender-skills/main/skills/blender-asset-qa/SKILL.md)
- 每件合并为一个静态网格。五款共用 8–15 个材质图元/件、约 1.21–2.67 万个三角面/件和 0.45–1.01 MB GLB/件。已离线解析资产，浏览器动态视角及整页帧率待空间页验收。 [Game optimization](https://raw.githubusercontent.com/el4cteo/blender-skills/main/skills/blender-game-optimization/SKILL.md)
