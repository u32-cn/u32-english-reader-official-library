# U32官方资料库

给 [U32英语阅读器](https://u32-english-reader.u32.cn/) 用的官方资料库。目前收录两套逐句中英对照读物，合计 2 个系列、5 部作品、384 篇、11,080 句：

- 《西游记》英文版 108 集（6,810 句、60,286 条词释义，A2，逐句配视频截图）
- 《新概念英语》第一至四册 276 篇（4,270 句、27,000 条词释义，A1/B1/B2/C1，无截图）

后续可持续加入其他作品。

站点首页：<https://u32-english-reader-official-library.u32.cn/>

<a href="docs/screenshot-home.jpg" target="_blank" rel="noopener"><img src="docs/screenshot-home.jpg" width="640" alt="资料库首页"></a>

<a href="docs/screenshot.jpg" target="_blank" rel="noopener"><img src="docs/screenshot.jpg" width="640" alt="阅读器载入本资料库后的界面"></a>

一行接入：在阅读器顶部点「载入」→「资料库管理」→ 添加 `https://u32-english-reader-official-library.u32.cn/library.json`。

## 数据

- 索引：`docs/library.json`（library v2 分层索引：根只存系列，系列/书各自存 `index.json`）
- 文章（中国古典名著）：`docs/library/chinese-classics/journey-to-the-west/ep001.json` ~ `ep108.json`（schema v1：每句 `en` / `zh` / `words`，另含选填 `explanation` 逐句解析、`shot` 逐句视频截图、`pronunciation` 读音表）
- 文章（英语学习）：`docs/library/english-learning/nce1/lesson_NN.json`、`nce2/`、`nce3/`、`nce4/`（同一 schema v1；第一册取课次 1/3/5…143 共 72 篇，其余三册为连号课文；暂无 `shot` 截图）
- 难度标签：西游记 A2；新概念第一册 A1、第二册 B1、第三册 B2、第四册 C1；标题、译文、词条均已就位，无需二次加工

## 截图（shot）规范

`sentences[].shot` 是本句的视频截图，选填。本库西游记 6,810 句已全部配图；新概念英语 276 篇暂无截图，`shot` 一律省略。

**尺寸与质量**

| 项 | 规格 |
|---|---|
| 推荐宽度 | **320 px**（等比缩放，视频帧通常 320×150） |
| 硬上限 | **宽度不超过 512 px** |
| 格式 | JPEG，`-q:v 8` 左右（320 宽典型 4–11 KB/张） |
| 显示 | 阅读器按**原始像素**显示，不放大；超过 512 px 才缩小 |

要求高清时可以直接出 512 宽，但不要超过；小图不要靠放大凑尺寸，只会发虚、体积还变大。

**内容要求**

- 一句一帧，取该句时间轴的中点。
- **必须裁掉烧录字幕条和黑边**。字幕与句子重复，看久了分不清是在读画面字幕还是读原文。
- 画面要对得上句子内容；对不上宁可省略 `shot`，也不要挂错帧。

**存放与引用**

- 图片放文章 JSON 同级的 `shots/<集名>/<三位序号>.jpg`，序号与 `sentences` 下标一致（从 001 起）。
- JSON 里写相对路径：`"shot": "shots/ep001/001.jpg"`。阅读器按文章 JSON 的地址解析，不要写成相对阅读器页面的路径。
- `tools/validate_index.py` 会校验 `shot` 非空且对应文件存在。

**体积参考**：320 宽 q8，108 集 6,810 句合计约 **57 MB**；512 宽约为 320 宽的 2.5 倍。


1. 在 `docs/library/` 下按 `<系列>/<书>/` 建子目录放文章 JSON（如 `docs/library/chinese-classics/new-book/ep001.json`）
2. 新书：在该系列的 `index.json` 的 `books` 数组追加，并新建该书的 `index.json`；新系列：在 `docs/library.json` 的 `series` 追加并新建系列 `index.json`
3. 文章的 `file` 写相对**所在书 `index.json`** 的路径（如 `ep001.json`）；随后运行 `python tools/validate_index.py --write` 回填数量并校验

## 接入方式

### 在线（推荐）

阅读器默认库列表已内置本库地址，打开 `https://u32-english-reader.u32.cn/` 点「载入」即可见「U32官方资料库」。若你之前移除过，可在「资料库管理」里重新添加上面的 URL。

### 本地

因浏览器禁止 `file://` fetch 本地 JSON，本地使用需起静态服务：

```bash
cd <本仓库>/docs && python -m http.server 8000
```

然后在阅读器「资料库管理」添加 `http://localhost:8000/library.json`。

## 目录

```
docs/
├── library.json                              根索引（library v2：只存系列）
├── library/
│   ├── chinese-classics/
│   │   ├── index.json                        系列索引（只存书）
│   │   └── journey-to-the-west/
│   │       ├── index.json                    书索引（只存文章）
│   │       ├── ep001.json … ep108.json       文章正文
│   │       └── shots/epNNN/NNN.jpg           逐句视频截图（320×150，相对文章 JSON 路径）
│   └── english-learning/
│       ├── index.json                        系列索引（只存书）
│       ├── nce1/                             index.json + lesson_1…143.json（72 篇）
│       ├── nce2/                             index.json + lesson_1…96.json（96 篇）
│       ├── nce3/                             index.json + lesson_1…60.json（60 篇）
│       └── nce4/                             index.json + lesson_1…48.json（48 篇）
├── index.html                                站点首页
├── llms.txt                                  AI 入口
├── screenshot-home.jpg                       首页截图
└── screenshot.jpg                            阅读器载入效果截图
tools/
└── validate_index.py                         索引校验 / 数量回填脚本
```

## 发布

- 源站：GitHub Pages，`main` 分支 `/docs` 目录
- 国内入口：`https://u32-english-reader-official-library.u32.cn/`（EdgeOne 回源 Pages，子域 = 仓库名）
- 更新文章后 `git push` 即生效；如页面缓存未刷，提交 EdgeOne 缓存刷新任务

## License

MIT
