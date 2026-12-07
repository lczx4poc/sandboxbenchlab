# sandboxbenchlab 测试平台 · 离线发行包

在若干台现场机上跑通验证过的那一套，打成可拷贝的离线包，
用于装到**没有外网**的 x86_64 / aarch64 物理机。

## 两个包，别装错

| 包 | 装在哪 |
|---|---|
| `…-rhel-x86_64.tar.zst` | RHEL / CentOS / Rocky / Alma / Oracle Linux / Fedora |
| `…-ubuntu-x86_64.tar.zst` | Ubuntu / Debian / Mint |

包里不含对方的系统包。装错会被安装脚本挡下来（会提示改用另一个包）。

## 装

```bash
tar --zstd -xf sandboxbenchlab-platform-*-rhel-x86_64.tar.zst -C /opt
cd /opt/sandboxbenchlab-*-rhel-x86_64
bash install.sh
```

装完自检：

```bash
bash check.sh
```

然后浏览器打开 `http://<本机IP>:8000`。

常用参数：

| 参数 | 作用 |
|---|---|
| `--dest /opt/sandboxbenchlab` | 平台装到哪（默认就是它；已装过则保留 data/ 与 evidence/） |
| `--port 8000` / `--unit sandboxbenchlab` | 端口与 systemd 单元名 |
| `--skip-deps` | 只装平台，不碰系统包（本机依赖已备齐时用） |
| `--skip-images` | 不 load 容器镜像（容器类用例将 BLOCKED） |
| `--refresh-assets` | 覆盖 `/opt/sandboxbenchlab` 下现场改过的资产 |

## 包里有什么

```
platform/ web/ catalog/ tools/ deploy/ docs/   平台本体（与 /opt/sandboxbenchlab 一致）
assets/opt_sandboxbenchlab/      /opt/sandboxbenchlab 的资产快照：辅助脚本、基准源码、配置矩阵、小规模数据
pkgs/rpm/ 或 pkgs/deb/  系统依赖（rpm 带 repodata，deb 带 Packages，都是本地源）
pkgs/pkglist.txt      安装时按这份清单装，和打包清单不会漂移
wheels/               pip 轮子：numpy pandas pillow python-docx faiss-cpu onnxruntime ray
images/               容器镜像 base:3 / db:1（docker-archive，podman 与 docker 都能 load）
bin/                  静态 ffmpeg、weed、warp、verilator 同版本源码
COMPONENTS.txt        各组件体积与文件数，核对有没有丢件
BUILD-INFO.txt        打包机、时间、系统、Python 版本
```

**不进包**：`evidence/`、`logs/`、`fio/`、`pg/`、`rel-fault-01/`、`s3/`、Kafka 数据、
`/opt/sandboxbenchlab/data/stor-algo-01/rand-*.bin`。这些是运行期产物，打进去等于把上一台机器的
读数当成新机器的事实；目标机第一次跑自己会生成。

## 装完缺什么怎么办

安装脚本每一步失败都只提示、不中断，最后统一列缺项。缺项只会让对应用例
显示 **BLOCKED**，不影响其他用例。补齐后重跑：

```bash
bash install.sh --skip-deps      # 或直接重跑 bash install.sh
```

`pkgs/MISSING.txt` 是打包时就没下到的包；`/var/log/sandboxbenchlab-offline-install.log`
是这次安装的完整日志。

## 现场要注意的三件事

1. **内核模块**：`sch_netem` 若缺失，RE 组的丢包注入会静默变成「指标为 0」。
   打包时带了 `kernel-modules-extra`，但装完后模块版本若比运行内核新，需要重启一次。
2. **verilator**：Debian 的 4.038 包缺 `include/verilated_std.sv`，APP-EDA-01 构建会失败。
   安装脚本会用随包的 verilator 源码补 `include/`；补不上会明确告警。
3. **静态 ffmpeg**：RHEL 的 `ffmpeg-free` 通常不带 libx264，APP-MEDIA-01 视频素材生成不了。
   包里带静态构建，安装时若发现系统 ffmpeg 缺 libx264 会自动接到 `/usr/local/bin/ffmpeg`。

## 重打一个包

包是在现场机上打的，改完平台代码后重新跑一遍即可（不需要联网也能重打，
只是依赖/轮子/镜像那几步会沿用本机已有的缓存）：

```bash
# 在任一现场机上执行（装到哪个发行版就用哪台打包）
bash /opt/sandboxbenchlab/deploy/offline/build_release.sh
```

产物在 `/root/sandboxbenchlab-release/`：

```
sandboxbenchlab-platform-<版本>-<日期>-<rhel|ubuntu>-x86_64.tar.zst
sandboxbenchlab-platform-<版本>-<日期>-<rhel|ubuntu>-x86_64.tar.zst.sha256
build-*.log        本次构建日志
pkgs-missing.txt   没下到的包
```

调试时可以 `--skip-images`（跳过镜像，快很多）、`--skip-pkgs`（跳过系统包）、
`--keep-stage`（保留展开目录，便于看包里到底有什么）。
