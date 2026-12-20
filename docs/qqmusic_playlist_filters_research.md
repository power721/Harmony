# QQ 音乐歌单筛选接入调查

调查日期：2026-12-20

## 结论

歌单广场筛选接在 QQ 音乐插件的在线歌单列表入口，分为读取分类和按分类取歌单两步。分类选项由 QQ 音乐动态返回，客户端保留分类 ID；显示名称只用于界面。

本次可以确认 QQ 音乐官网歌单广场入口是 `https://y.qq.com/n/ryqq/playlist`，并从浏览器记录确认分类加载与分类歌单查询。产品交互只需要分类筛选；没有排序或子分类选择。应用通过接口的 `page/size` 在网格滚动到底部时续载，不展示分页控件。记录里样例请求从 `page=0` 开始。

## 官方来源与观察

1. QQ 音乐歌单广场：[https://y.qq.com/n/ryqq/playlist](https://y.qq.com/n/ryqq/playlist)。这是官网的歌单广场路由。
2. 用户更新的本地浏览器记录 `/home/harold/workspace/qq-music-api/result.txt` 显示同一批请求包含：
   - `music.playlist.PlayListCategory.get_category_content`：`category_id=3317`、`size=20`、`page=0`、`use_page=1`。响应列表在 `req_1.data.content.v_item`，总数在 `total_cnt`；每个 `v_item` 的歌单字段在 `basic` 下，包括 `tid`、`title`、`desc`、`cover`、`creator`、`song_cnt`、`play_cnt`、`fav_cnt` 和 `v_tag`。
   - AI 歌单分类 `category_id=9527`、`source=1` 走独立方法 `music.playlist.AiPlCategory.get_ai_category_content`，参数仍为 `caller/category_id/size/page/use_page`，返回结构同样是 `data.content.total_cnt` 和 `v_item[].basic`。
   - 先前同一记录中的 `music.playlist.PlaylistSquare.GetAllTag` 返回 `data.v_group[].v_item[]`，用于发现分类分组及分类项。

原始浏览器记录含登录 Cookie 和令牌，不应复制到代码、日志、提交或研究笔记。

当前字段已经足够实现官网当前使用的分类筛选和滚动续载。若官网后续调整分页行为，再用第二页请求确认 `page` 增长方式以及 `total_cnt` 与列表长度的关系。

## 当前项目接入位置

- QQ 音乐插件的客户端封装在 `plugins/builtin/qqmusic/lib/client.py`；歌单列表和详情均通过该客户端聚合。
- 官方/直连请求适配在 `plugins/builtin/qqmusic/lib/qqmusic_client.py`，通过现有签名请求封装调用 `GetAllTag`；普通分类调用 `get_category_content`，`source=1` 的 AI 分类调用 `get_ai_category_content`。
- UI 入口在 `plugins/builtin/qqmusic/lib/online_music_view.py`，用分类组和分类项两级下拉框及滚动续载网格展示歌单；点击卡片沿用现有在线详情视图。
- 远程兜底 API `plugins/builtin/qqmusic/lib/api.py` 仍没有歌单广场筛选接口；歌单广场通过 QQ 音乐客户端/服务适配读取。

## 建议的数据契约

分类组和分类项由 `GetAllTag` 动态提供；第一级下拉框选择分类组，第二级下拉框列出该组分类项。列表查询使用 `{category_id, page, page_size, source}`；普通分类调用 `PlayListCategory.get_category_content`，AI 分类根据 `source=1` 调用 `AiPlCategory.get_ai_category_content`。两者请求映射均为 `caller/category_id/size/page/use_page`。

进入歌单广场时异步加载分类；切换分类时重新加载第一批歌单；滚动到底部时沿用当前分类请求下一批。筛选元数据失败时可以重试，歌单列表失败时保留当前分类。

当前看到 `page=0,size=20,use_page=1`，列表响应提供 `total_cnt`。列表项从 `basic` 归一化为插件现有歌单数据形状：`tid` 映射歌单 ID、`title` 映射名称、`creator.nick` 映射创建者、`cover.default_url`（必要时 `medium_url`）映射封面。UI 用滚动续载隐藏页号和分页按钮。

## 约束与风险

- 官网请求使用带签名参数的 POST 批量请求，并包含公共请求字段；分类列表查询的浏览器记录还带登录态 Cookie。应通过项目已有 HTTP 和凭据封装发请求，不要把 Cookie、签名或令牌样例落盘或打印。尚需确认游客模式可否访问列表。
- 分类树和标签可能变更，客户端应以远端数据为准，并对缺失/未知 ID 做容错。
- 歌单内容详情与歌单广场发现是两类操作。现有详情方法不能替代按筛选条件查询广场列表。
- 若官方请求必须使用登录态，需分别验证游客和已登录行为；筛选列表是否需要登录当前没有一手证据。

## 验收抓包清单

- 分类加载接口 `GetAllTag` 和分类响应 `v_group[].v_item[]` 已确认。
- 切换分类一次并向下滚动，确认列表请求使用选中分类 ID 并续载下一批。
- 确认游客状态与登录状态下请求成功性及响应差异。
- 在线请求验证后，再决定是否增加精简响应样例用于回归检查。
