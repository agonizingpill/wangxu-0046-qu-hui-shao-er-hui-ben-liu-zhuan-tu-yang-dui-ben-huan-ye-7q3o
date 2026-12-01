# 取绘 · 少儿绘本流转图样对本换页

竹桥亲子阅读站维护两个印次的虚构绘本《风车洼的手套》。过去凭封面和页码补配，两个印次同名且内页近似，图样倒放时容易装反，补描照片和实物捐页也没有分账。服务接收流转册、印次图样采点、备选活页来源及人工朝向凭证，向借阅岗输出恢复投放的装页签收记录。全部图样为合成二值特征。

| 角色 | 工作 |
|---|---|
| operator | 登修补、备选页出处、图样采点与实际朝向 |
| admin | 维护参考采集，独立签放 |
| viewer | 查册版、修复案和已签凭证 |

1. 09:00 竹桥借包 `WIND-BAG-04` 第 2 页错装。
2. 09:05 查第一印 `WIND-P1` 的 24 位图样谱。
3. 09:10 录进活页 `LEAF-WRONG-2`，发现外观很近却是第二印。
4. 09:15 使用第一印合法留存的 `LEAF-DONOR-2`。
5. 09:18 采点发现方向需转 180°，更正后重扫页角。
6. 09:22 按右侧装订标记现场复核标题正向。
7. 09:26 主管独立签装页，列出来源、采点和朝向证据。
8. 09:30 借阅岗回读签收并登记案号，两个印次账目保持独立。

## 运行和 API

```sh
cp .env.example .env
docker compose config --quiet
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
```

用 `docker compose port gateway 80` 查地址。访问 `GET /health` 和 `GET /openapi.json`。通过 `POST /auth/login` 提交 `username`、`password` 获取 Bearer Token。演示 `admin`、`operator`、`viewer` 的密码依次为 `admin-wangxu-demo`、`operator-wangxu-demo`、`viewer-wangxu-demo`。

查 `GET /picture-editions/WIND-P1` 和 `GET /circulating-copies`。用 `POST /binding-repairs` 开案，依次调用 `/binding-repairs/{code}/samples`、`/matching`、`/orientation`、`/release`。异步作业用 `GET /jobs/{id}`，案卷用 `GET /binding-repairs/{code}`。seed 含两个印次、流转册、参考图样及三种备选页，并为每个印次生成首版在用判页模型。

### 判页模型版本与盲测切换

图样复刻一入库，在用判页模型不会被静默替换。同一实物页的全部采点整组分配给训练或盲测（`POST /picture-editions/{code}/sample-groups`，新复刻随组归档），盲测采点不进入任何训练集。新版先 `POST /picture-editions/{code}/model-versions` 冻结训练摘要与权重成为候选，再 `POST /picture-editions/{code}/blind-evaluations` 与现用版跑**同一批盲测采点**：认对次数不减、错认页码或朝向次数不增才达标。盲测期间照常接单判页；只有 `POST /picture-editions/{code}/model-versions/promote` 凭一份仍有效且达标的评测一次性切换，旧版退役、每印次至多一个在用版（部分唯一索引保证）。

发布前若撤回盲测采点（`POST .../sample-groups/{id}/withdrawal`）或现用模型已被替换，历史评测立即标记 `valid=false`，必须重新评测通过才能发布。排队的判页任务在接单时钉住当时的在用模型（`jobs.model_version`），结果内回查 `model_version` 与 `training_sha256`，切换不影响在途任务。

| 技术 | 职责 |
|---|---|
| Python 3.12 / FastAPI | 册版、保留、修复与签放 |
| NumPy | 位可靠性训练和加权 Hamming |
| PostgreSQL | 册版、图样、来源和装页 |
| Redis / Nginx | 心跳、API 网关 |
| Compose | 五服务和健康检查 |

`.env.example` 保存三端口、数据库、JWT、种子配置。初次种子可设 `DEMO_ADMIN_PASSWORD`、`DEMO_OPERATOR_PASSWORD`、`DEMO_VIEWER_PASSWORD`，关闭用 `SEED_DEMO=false`。本机在 `backend/` 安装 `requirements.txt` 后，设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET`、`PROJECT_ID`，分别运行 `uvicorn main:app` 和 `python -m core.queue_worker`。

## 模型

逐位权重由同版不同页之间的出现均衡及同页对齐复刻的一致性决定，权重归一化。查询特征分别原向与反向，与同印次页比较加权 Hamming。绝对距离与第二名边界同时合格才进入候选；至少四页各两个复刻。每次建版冻结训练集 SHA-256 与权重，判页任务接单时钉住版本，签发另检源印次、工作坊授权、人工朝向、装订边、来源唯一耗用，并核对结果所用版本的训练摘要未被替换。

`backend/domain/` 含册版、流转、采集、算法、装页与判页模型版本管理（`page_model.py`、`page_model_routes.py`）。`backend/migrations/` 管领域存储。 `Fault`、`Source`、`Side`、`Allocation` 见 `domain/contracts.py` 和迁移 010、020、030、040。MIT License，见 [LICENSE](LICENSE)。
