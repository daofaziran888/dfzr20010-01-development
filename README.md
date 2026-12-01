# 体育赛事编排调度服务

赛程主管、裁判组和代表队通过调度服务管理比赛项目、场次编排、成绩录入和排名计算，确保每个赛项的赛程不冲突、成绩可溯源。

运行 `make setup` 安装依赖，`make run` 启动服务。OpenAPI 规范位于 `/openapi.json`，交互式接口文档位于 `/docs`。运行 `make test` 检查服务契约。

```sh
curl http://127.0.0.1:8000/api/health
curl -X POST http://127.0.0.1:8000/api/dispatch/jobs -H 'Content-Type: application/json' -d '{"reference":"RADIO-017","message":"发送排期"}'
curl -X POST http://127.0.0.1:8000/api/dispatch/claim -H 'Content-Type: application/json' -d '{"worker":"node-01"}'
curl http://127.0.0.1:8000/api/dispatch/jobs
```

用领取响应中的 `id` 与 `token` 向 `POST /api/dispatch/jobs/{id}/ack` 发送完成回执。租约有效期为 60 秒。重复投递相同编号及内容会返回原记录，编号冲突或租约失效返回 HTTP 409。数据保存在 `backend/runtime/`。`POST /api/intake/{模块}` 按各模块的字段契约登记资料。

## 清场交接与提前开场

同一块场地上前后两场之间需要清场。`clearance` 模块（清场确认单）把「前一场次 → 后一场次」这一对场次串起来，供调度员核准后一场的开场时间：

- `GET /api/clearance/handover?venue=主体育场&date=2026-09-01`：交接视图。按仍有效的已发布场次（`已确认`，且未被时间线撤回）重算相邻两场，前一场取消后自动落到实际需要清场的那一对。
- `GET /api/clearance/occupancies?venue=主体育场`：按场地+时间列出最先占用和可继续核准的办理记录。
- `POST /api/clearance` 登记确认单（场地、前一场次、后一场次、申请开场时间），只覆盖所列场地和相邻场次。
- `POST /api/clearance/{id}/actions`：`核验清场`（核实后置为 `已确认`）、`补报清场完成`、`延续预留`、`退回重排`。动作报文可用 `values` 附带 `清场完成时间`、`现场签认人` 等字段。
- `POST /api/match_slot/{id}/actions` 的 `发布赛程` 接受 `values.清场确认单` 与 `values.提前开场时间`，只有已核实、且所列相邻场次仍有效的确认单才能开场；开场记录写入场次的 `开场采用记录`，赛后可以回查。

```sh
curl -X POST http://127.0.0.1:8000/api/clearance -H 'Content-Type: application/json' \
  -d '{"values":{"场地名称":"主体育场","前一场次":2,"后一场次":3,"申请开场时间":"2026-09-01 12:30"}}'
```
