# AdGuard Home Filter Lists

整合上游过滤规则源，自动去重合并，生成可用的过滤器列表。

## 规则源

| 名称 | 说明 | 仓库 |
|------|------|------|
| AWAvenueAds | 秋风广告规则 | [TG-Twilight/AWAvenue-Ads-Rule](https://github.com/TG-Twilight/AWAvenue-Ads-Rule) |
| Github Hosts | GitHub加速 | [ineo6/hosts](https://github.com/ineo6/hosts) |
| FCM Hosts | FCM推送规则 | [cagedbird043/fcm-hosts-next](https://github.com/cagedbird043/fcm-hosts-next) |
| shiyi | 拾遗补充集（GOODBYEADS 补充规则），同步进 `upstream/shiyi.txt` | [liuzq2002/shiyi](https://github.com/liuzq2002/shiyi) |
| ~~AdBlock DNS Lite~~ | ~~去重合并广告过滤规则~~（暂未启用） | [217heidai/adblockfilters](https://github.com/217heidai/adblockfilters) |

## 产物位置

| 文件 | 说明 |
|------|------|
| `output/filters.txt` | 最终合并去重后的规则文件，可导入 AdGuard Home |
| `output/dedup-log.txt` | 去重日志，记录被合并的重复规则 |
| `output/shiyi-report.txt` | shiyi 同步报告（收录/剔除/冲突） |

## 直达链接

| 链接 | 说明 |
|------|------|
| [filters.txt](https://raw.githubusercontent.com/lisrain/AdGuard-Home-config/refs/heads/master/output/filters.txt) | GitHub 直连 |
| [filters.txt (镜像)](https://v4.gh-proxy.org/https://raw.githubusercontent.com/lisrain/AdGuard-Home-config/refs/heads/master/output/filters.txt) | 国内镜像 |

## 导入 AdGuard Home

1. 下载 `output/filters.txt`
2. AdGuard Home 后台 -> 过滤器 -> 添加自定义规则列表
3. 填入规则文件的 URL 或本地路径

## 分层结构

规则来源互不干扰，由脚本在构建时整合：

| 层 | 位置 | 谁维护 | 是否入库 |
|---|---|---|---|
| 上游规则 | `upstream/awavenue.txt` 等 | AWAvenue / ineo6 / fcm | 否 |
| shiyi 补充集 | `upstream/shiyi.txt` | 脚本生成 | 否 |
| 手工规则 | `custom/user-rules.txt` | 你本人 | 是 |
| 最终产物 | `output/filters.txt` | 脚本合并 | 是 |

`custom/user-rules.txt` **只放手工录入的规则**，不含任何 shiyi 内容。
shiyi 的规则由 `scripts/sync_shiyi.py` 汇总到 `upstream/shiyi.txt`，
合并时与上游、手工规则一起去重，同域冲突以手工规则为准。

## shiyi 补充集同步

```bash
python scripts/sync_shiyi.py                       # 生成 upstream/shiyi.txt + 报告
python scripts/sync_shiyi.py --dry-run             # 只出报告，不写文件
python scripts/sync_shiyi.py --no-download         # 只用 upstream 缓存
python scripts/sync_shiyi.py --include-protected   # 忽略误杀保护强制收录
```

处理流程：

1. 下载 shiyi 的 `block` / `allow` 两份规则
2. 规范化写法（`^important` → `^$important`、`@@domain^` → `@@||domain^` 等）
3. 与 `custom/` 手工规则去重 —— **手工优先**，重复条目不写入 shiyi.txt
4. 剔除 git 历史中被本人账号裁决删除的规则（误杀保护）
5. 按 shiyi 原始分组输出，附父子域冲突报告

运行日志只打印摘要：先给出收录/剔除的条数，再按分节列出明细，
每节最多 10 条，超出部分提示「见 shiyi.txt」，避免刷满 CI 日志。

### 误杀保护规则

只认可**本人账号**提交的删除，且需同时满足：

| 条件 | 说明 |
|---|---|
| 作者不是机器人 | 忽略 `github-actions[bot]` 等自动提交 |
| 单次删除 ≤ 10 条 | 超过视为重构，不算裁决 |
| 提交说明含裁决意图 | `误杀` / `误拦截` / `放行` / `移除` / `删除` |
| 不在 `OVERRULED_COMMITS` | 已被重新裁决的提交，例如 2ed3485 删了 `dns.m.sm.cn`，现在需要它配合 `denyallow` 拦神马广告 |

### 手工规则清理

若 `user-rules.txt` 里混入了与 shiyi 重叠的规则，用这个脚本清理：

```bash
python scripts/purge_manual_dups.py            # 预览
python scripts/purge_manual_dups.py --apply    # 写入
```

规则被清空后失去归属的注释会一并删除。

## GitHub Actions

- 定时任务：每天北京时间 03:00 和 15:00 自动执行
- 产物提交到仓库 `output/` 目录
- 也会上传到 Actions Artifacts

## 智能去重

- 支持 Hosts 格式 (`0.0.0.0 domain.com`) 和 Adblock 格式 (`||domain.com^`)
- 同一域名不同格式视为重复，**保留更强的写法**
  （`$important` > 普通，`$denyallow` 次之），避免上游覆盖 custom 规则
- 被 AWAvenue 移除的域名不会连带删除 custom 中的同域规则
- 放行规则 (`@@||domain.com^`) 不参与去重，全部保留

## 目录结构

```
├── scripts/
│   ├── merge_filters.py         # 合并去重脚本
│   ├── sync_shiyi.py            # 生成 upstream/shiyi.txt
│   └── purge_manual_dups.py     # 清理 user-rules 中与 shiyi 重叠的规则
├── custom/
│   └── user-rules.txt           # 纯手工规则（入库）
├── upstream/                    # 上游规则与 shiyi 汇总（git忽略）
├── output/                      # 生成的规则文件
└── .github/workflows/
    └── build.yml
```

## 致谢

感谢以下仓库提供规则数据：

- [TG-Twilight/AWAvenue-Ads-Rule](https://github.com/TG-Twilight/AWAvenue-Ads-Rule) - 秋风广告规则
- [ineo6/hosts](https://github.com/ineo6/hosts) - GitHub 加速 hosts
- [cagedbird043/fcm-hosts-next](https://github.com/cagedbird043/fcm-hosts-next) - FCM 推送 hosts
- [liuzq2002/shiyi](https://github.com/liuzq2002/shiyi) - 拾遗补充集
- [217heidai/adblockfilters](https://github.com/217heidai/adblockfilters) - 去重合并广告过滤规则
- ~~[maxiaof/github-hosts](https://github.com/maxiaof/github-hosts)~~ - 前 GitHub 加速 hosts 上游

## License

本仓库脚本代码采用 [MIT 许可证](LICENSE)。

上游过滤规则数据的许可证如下：

| 规则源 | 许可证 |
|--------|--------|
| AWAvenue-Ads-Rule | GPL-3.0 |
| shiyi | MIT |
| adblockfilters | GPL-3.0 |
| ineo6/hosts | MIT |
| fcm-hosts-next | MIT |
