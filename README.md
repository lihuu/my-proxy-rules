# my-proxy-rules

统一、去耦合的代理分流规则源仓库：用纯 JSON 维护自建分流桶（不绑定任何客户端的出站策略名），通过 [`scripts/build.py`](scripts/build.py) 与 GitHub Actions 每日同步上游规则集，自动编译输出多端通用的 `.list` 规则集。

## 目录结构

```text
sources/
  custom/           # 6 个自建分流桶（JSON，无出站名）
    strict-isp.json
    play-cdn.json
    proxy.json
    downloads.json
    direct.json
    reject.json
  upstream.json     # 活跃上游规则集与可选 geodata URL
scripts/
  build.py          # 纯标准库 Python 3 编译脚本
dist/
  shadowrocket/     # 2 列纯净格式（TYPE,VALUE），无策略名；供 Shadowrocket / 自研安卓端
  quanx/            # 3 列格式（qx_type, value, placeholder）；供 Quantumult X 及 DAE 本地解析
.github/workflows/
  sync.yml          # 每日定时同步并仅在 dist/ 有变化时提交
```

## 规则分桶

### 自建分流桶（`sources/custom/`）

| 桶名 | 用途 | 备注 |
| --- | --- | --- |
| `strict-isp` | 高风控业务（Google 账号/API/Gemini/Play 控制面、Meta/Muse、X/xAI/Cursor） | 建议走固定低风控 ISP 出口；导入自 `lihuu/Rules-For-Quantumult-X` `isp-exit.list` |
| `play-cdn` | Google Play 下载负载 CDN 例外 | **必须排在 `strict-isp` 之前**，避免 `xn--ngstr-lra8j.com` 走双跳 ISP 链卡顿 |
| `proxy` | 普通代理（Google 核心、Apple Intelligence/Siri、个人常用代理域名） | 不再耦合 DAE `failover` / `canary` 出站组名 |
| `downloads` | 匿名大文件下载（Releases / LFS / Docker / npm / PyPI / crates / Maven / PyTorch） | 可按需指向低倍率节点 |
| `direct` | 手写直连规则 | 国内全量由各端 `geosite:cn` / `geoip:cn` 或下方同步列表负责 |
| `reject` | 屏蔽 / 去广告规则 | 当前为手写屏蔽域名，后续可挂接去广告上游列表 |

### 上游同步（`sources/upstream.json`）

| 名称 | 类型 | 说明 |
| --- | --- | --- |
| `openai` | `rule_sets` | `blackmatrix7/ios_rule_script` OpenAI |
| `claude` | `rule_sets` | `blackmatrix7/ios_rule_script` Claude |
| `ai` | `rule_sets` | `limbopro/Profiles4limbo` AI Platforms |
| `apple` | `rule_sets` | `blackmatrix7/ios_rule_script` Apple |
| `adblock-mobile` | `rule_sets` | `TG-Twilight/AWAvenue-Ads-Rule`（轻量低误杀，默认 `reject`，供手机端） |
| `adblock-gateway` | `rule_sets` | `blackmatrix7/AdvertisingLite`（中量覆盖全，默认 `reject`，供局域网网关） |
| `geosite-cn` | `geodata` | 仅给不支持 `geosite.dat` 的端使用 |
| `geoip-cn` | `geodata` | 仅给不支持 `geoip.dat` 的端使用 |

## 各端接入约定

- **DAE（局域网网关）**：本仓库不直接生成 `.dae`（因为 DAE 规则耦合各设备出站组名）；网关侧统一拉取 `dist/quanx/*.list`（或 `dist/shadowrocket/*.list`）在本地脚本中绑定出站并生成 `.dae`，去广告接入 **`adblock-gateway.list`**（叠加 `reject.list`）；继续使用原生 `geosite:cn` / `geoip:cn`；确保 `play-cdn` 排在 `strict-isp` 之前。
- **自研安卓端 / Shadowrocket**：使用 `dist/shadowrocket/*.list`，去广告接入轻量 **`adblock-mobile.list`**（叠加 `reject.list`）；无 `.dat` 环境按需引用 `geosite-cn.list` / `geoip-cn.list`。
- **Quantumult X**：引用 `dist/quanx/*.list`，去广告接入轻量 **`adblock-mobile.list`**；在 `[filter_remote]` 中通过 `force-policy=<你的策略名>` 覆盖默认占位策略（普通分流为 `proxy`，`direct`/`geosite-cn`/`geoip-cn` 为 `direct`，`reject`/`adblock-mobile`/`adblock-gateway` 为 `reject`）。

> **说明**：`dist/quanx/*.list` 会自动跳过 QuanX 不支持的规则类型（如 `GEOSITE`、`USER-AGENT`、`URL-REGEX` 等）并输出统计。

## 本地构建

```bash
# 仅构建自建 JSON 桶（离线）
python3 scripts/build.py --custom-only

# 完整构建（含上游规则集 + geosite-cn / geoip-cn）
python3 scripts/build.py

# 如需通过本地代理拉取上游
python3 scripts/build.py --proxy socks5h://127.0.0.1:10808
```

若某条上游拉取失败且 `dist/` 中已存在旧文件，脚本默认保留旧文件并打印 `[WARN]`（加 `--strict` 则直接报错退出）。生成文件头不包含时间戳，避免无实质规则变更时触发每日空提交。

## 说明

仓库保持纯公共分流规则集（不含个人私有域名）；如需个人本地直连/代理域名，请在各客户端本地配置中维护。
