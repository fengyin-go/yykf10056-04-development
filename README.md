# 农田托管调度台

农技员编排托管田块、分配农机与作业时序，各方签收农事后按统一作业计划执行。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 田块登记 | `field` | 田块 | 田块编号、面积亩、土壤类型 |
| 农时编排 | `season` | 农时 | 农时名称、起止日期、作物类型 |
| 农机调度 | `machine` | 农机 | 农机编号、农机类型、驾驶员 |
| 作业通知 | `task` | 作业单 | 作业日期、作业类型、田块编号 |
| 耕耘记录 | `tillage` | 耕耘记录 | 作业日期、耕地深度、旋耕次数 |
| 播种记录 | `seed` | 播种记录 | 播种日期、种子品种、播种量斤 |
| 灌溉安排 | `irrigate` | 灌溉安排 | 灌溉日期、灌溉方式、水量方 |
| 施肥记录 | `fertilize` | 施肥记录 | 施肥日期、肥料种类、用量公斤 |
| 植保记录 | `pesticide` | 植保记录 | 施药日期、药剂名称、用量毫升 |
| 收获安排 | `harvest` | 收获安排 | 收获日期、预计产量、收割方式 |
| 烘干批次 | `drying` | 烘干批次 | 批次编号、进粮日期、水分率 |
| 仓储记录 | `storage` | 仓储记录 | 入库日期、仓号柜号、入库重量 |
| 品质检测 | `quality` | 品质检测 | 检测日期、样本编号、检测项目 |
| 变更签收 | `change` | 变更单 | 变更事项、影响田块、生效日期 |
| 田管进度 | `progress` | 田管进度 | 田块编号、当前阶段、完成率 |
| 农事笔记 | `note` | 农事笔记 | 记录日期、田块编号、观察内容 |
| 农技交接 | `handover` | 交接单 | 交出人员、接班农技、田块、接班时刻、遗留事项 |
| 接班办理凭证 | `handover_token` | 接班办理凭证 | 交接单、田块编号、接班时刻、凭证状态 |
| 现场办理记录 | `field_claim` | 现场办理记录 | 田块编号、经办人、凭证编号、实际用量公斤 |
| 季末计划 | `seasonplan` | 季末计划 | 季度名称、耕种方案、植保方案 |
| 产量记录 | `cropyield` | 产量记录 | 田块编号、实收产量、亩产公斤 |
| 测土配方 | `soil` | 测土配方 | 采样日期、氮含量、磷含量 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
- 动作接口可带 `values`（经办人、凭证编号、实际用量公斤等），由领域服务校验。

## 交接办理与现场资格

交接单只登记接班人和遗留事项，不能替代田块作业的实际办理。田块作业的
办理资格按“办理项”（一条施肥记录）发放，写在同一田块不再整块锁死。

1. 交班人登记交接单时写明覆盖的 `田块`（逗号分隔）和 `接班时刻`，执行
   “完成交接”或“接班办理”生成接班办理凭证（`handover_token`）。
2. 原经办从施肥记录执行“现场办理”领走现场资格；此时接班凭证不能再用，
   接班人从 `GET /api/business/handover-work/{经办人}` 只看到还在等哪一笔
   交回或实用回执，拿不到第二份执行资格。
3. 原经办执行“交回待用料”并确认未实际使用后，资格释放，接班人可在自己
   的作业入口执行“现场办理”接手；原办理凭证失效，但 `现场办理记录` 保留
   接手人、时刻和田块，原经办仍能追溯。
4. 执行“实用回执”把实际用量、实际施用时刻、实际经办写回施肥记录，并同步
   到交接单的 `办理明细` / `办理实况`。回执丢失后重进原办件（`重进原办件`
   动作或 `GET /api/business/fertilize-actual/{id}`）按原结果返回，重提不会
   改写原时间、原用量或原经办。
5. 两班同时提交用肥确认时，`store.edit_many` 用同一把 SQLite 写锁串行核对
   同办理项的占用，只有仍握现场资格的一班生效。
6. 凭证只覆盖交班人写明的田块：拿 22 号田的凭证办 23 号田会被拒绝。

相关接口：`GET /api/business/handover-pending/{交接单id}`（交接清单里哪些
待办已被占用）、`GET /api/business/handover-tokens/{交接单id}`（凭证台账）。
