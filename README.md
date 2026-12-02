> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 电子发票自助入口实验

电子票据产品运营维护开电子发票入口曝光请求，生成同层实验中可用的自助开票分流单。按客户端版本和开票入口支持情况，在不重叠的实验区间内为用户分派一个入口。

## 快速运行

在工程根目录执行以下命令。Python 使用 3.11，运行只需要标准库。

```sh
PYTHONPATH=src python3 -m invoice_entry demo
PYTHONPATH=src python3 -m invoice_entry seed
PYTHONPATH=src python3 -m invoice_entry request sample_data/request.json
PYTHONPATH=src python3 -m unittest
```

`demo` 单次输出正常请求、增量变更、异常结果和回滚结果，使用临时目录。演示查询为 `e invoice channel:merchant`。入口暂停时给客服引导。真实曝光偏移达到阈值时，当前实验纪元持久化熔断。

容器启动后可查看服务状态及当前发布版。

```sh
docker compose up -d --build
curl -sf http://127.0.0.1:18205/healthz
curl -sf http://127.0.0.1:18205/routes
curl -sf http://127.0.0.1:18205/api/invoice/entry \
  -H 'Content-Type: application/json' --data-binary @sample_data/request.json
```

`seed`、`request`、`publish`、`rollback`、`health`、`routes`、`serve`、`exposure`、`completion`、`closure` 可通过 `python3 -m invoice_entry --help` 查看。`--db` 指定持久化位置，默认 `var/catalog.sqlite`。Compose 数据存放在命名卷中，重建服务容器后仍有效。支持具备 pytest 的环境直接执行 `pytest -q`。

结项链路：先经 `/api/invoice/entry` 取得分派，再用 `/api/exposures` 确认真实曝光；开票办成后 `/api/completions` 受理办结（无确认曝光不计入、同发票不重复计）；最后 `/api/closures` 签发不可变结项单，同时给出首次分派（ITT）与实际开成入口（PP）两套办成率及跨入口 crossover，据此输出新入口 `retain`/`hold`/`retire` 的常驻判定。

## 使用说明

- [接口、数据和发布约定](docs/SPEC.md)
- [业务模块与边界操作](docs/DEPTH.md)
- [实际演练步骤](docs/OPERATIONS.md)
- [维护时的隐私与权限约定](docs/ACCESS.md)
