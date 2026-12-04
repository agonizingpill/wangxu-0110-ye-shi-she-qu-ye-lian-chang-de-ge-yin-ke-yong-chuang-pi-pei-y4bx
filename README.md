# 夜室

社区共享排练室按场地容量、夜间开放时段和真实隔音测次提供可预约窗口。管理员发布隔音特征契约，预约员绑定经独立验收的测次。系统将原生测次和经许可保守换算的测次分别标记，异常或过期数据送入复核队列。

## 本地运行

使用 Python 3.11.2，直接运行：

    python3 -m app demo
    python3 -m unittest
    python3 -m app seed
    python3 -m app call active-contract --role viewer --body '{}'
    python3 -m app call search --role viewer --body '{"day":"2026-12-18","starts":1140,"ends":1280,"group_size":6,"minimum_duration":45,"district":"South"}'
    python3 -m app call browse-next --role viewer --body '{"result":1,"limit":2}'

演示在临时数据库依次获取可预约结果、确认一项预留，并尝试为同一窗口重复占位。正式运行时在数据目录使用 SQLite WAL。查看 [服务命令](docs/http.md)、[隔音测次](docs/acoustics.md) 和 [预约流程](docs/rehearsal-window.md)。

`search` 会把首次搜索时全部合格空闲窗口按排名冻结成续看快照，响应里的 `next_cursor` 指向后续窗口。`browse-next` 凭游标领取同一页：两台设备拿同一游标看到相同顺序、回执和下一个游标；被柜台先占或失去资格的窗口留在原位并标为 `skipped`，重新可订也不回插；重试不重复领页，订不了的当场标出，翻到底返回 `exhausted`。`hold-page` 凭页面回执办理预留，并发占位只有一个赢家。

## Docker

    docker compose up -d --build --wait
    docker compose exec -T api python3 -m app seed
    curl -fsS http://127.0.0.1:18709/health
    docker compose exec -T api python3 -m unittest

HTTP 会话通过 POST /session 取得。读取开放窗口使用 viewer，登记测次和预留使用 operator，复核测次与确认预约使用 admin。各服务的健康检查、存储快照和审计见 [部署说明](docs/operating.md)。示例凭据仅用于本地演示。
