# 第三方组件与许可

[项目许可](LICENSE)适用于本项目的自有代码。第三方组件由各自的权利人授权。本页区分仓库中实际附带的代码和安装时另外获取的依赖。

## 随源码提供的前端库

[Axios 1.12.2](https://github.com/axios/axios/tree/v1.12.2) 使用 MIT 许可。仓库包含上游发布包的 [axios.min.js](static/vendor/axios.min.js) 和[完整版权及许可声明](static/vendor/axios.LICENSE.txt)。复制或再分发时请保留该声明。可从 [npm 发布包](https://registry.npmjs.org/axios/-/axios-1.12.2.tgz) 取得同一版本。

## PDF 处理

[PyMuPDF 1.28.2](https://pypi.org/project/pymupdf/1.28.2/#files) 由 Artifex 提供 [AGPLv3 和商业许可两种选择](https://pymupdf.io/licensing)。本项目采用 AGPLv3，使用 PyMuPDF 读取 PDF、核对原文单元格和生成合成样例。生成的 PDF 在 Producer 字段中标明 PyMuPDF、MuPDF 版本和 Artifex 署名。项目不使用 PyMuPDF Office。

发布修改版时请标明修改和日期，保留适用的版权及许可声明，并按 AGPLv3 提供完整对应源码。通过网络向用户提供修改版时，须让所有远程交互用户能显著、免费地取得所运行版本的完整对应源码，详见 [AGPLv3 第 13 条](https://www.gnu.org/licenses/agpl-3.0.html#section13)。请相应更新[页面页脚](static/index.html)中的链接。

## Python 依赖

下表按 [Windows 锁定清单](requirements.lock.txt)列出运行、测试和间接依赖。许可依据为对应版本安装包的元数据与许可文件。`OR` 表示可选择其中一种许可，`AND` 表示两者均适用。

| 许可 | 依赖及版本 |
| --- | --- |
| MIT | `annotated-doc==0.0.5`、`annotated-types==0.8.0`、`anyio==4.15.1`、`fastapi==0.143.0`、`h11==0.16.0`、`iniconfig==2.3.1`、`pluggy==1.6.0`、`pydantic==2.14.0`、`pydantic_core==2.50.0`、`pyee==13.0.1`、`PyMySQL==1.2.3`、`pytest==9.1.1`、`python-docx==1.2.0`、`SQLAlchemy==2.1.4`、`typing-inspection==0.4.4` |
| BSD-3-Clause | `click==8.5.0`、`colorama==0.4.6`、`httpcore==1.0.9`、`httpx==0.28.1`、`idna==3.20`、`lxml==6.1.3`、`pycparser==3.11`、`starlette==1.7.0`、`uvicorn==0.54.0` |
| Apache-2.0 | `opentelemetry-api==1.45.1`、`playwright==1.63.0`、`python-multipart==0.0.32` |
| AGPLv3（本项目选用）或 Artifex 商业许可 | `pymupdf==1.28.2` |
| Apache-2.0 OR BSD-2-Clause | `packaging==26.3` |
| Apache-2.0 OR BSD-3-Clause | `cryptography==50.0.2` |
| BSD-2-Clause | `Pygments==2.21.0` |
| MIT AND PSF-2.0 | `greenlet==3.5.6` |
| MIT-0 | `cffi==2.1.1` |
| MIT-CMU | `pillow==12.3.0` |
| MPL-2.0 | `certifi==2026.7.22` |
| PSF-2.0 | `typing_extensions==4.16.0` |

仓库不附带 Python 安装包、虚拟环境、数据库或浏览器。MySQL、Edge 及旧版 DOC 转换所需的 Word 或 WPS 均由使用者自行安装并遵守各自许可。

如需另行分发安装包、容器或离线依赖，请核对实际包含的二进制文件、原生库、字体及驱动，保留所需的 LICENSE、NOTICE、版权声明并满足适用的源码提供义务。例如 certifi 采用 [MPL 2.0](https://www.mozilla.org/MPL/2.0/FAQ/)，Playwright 发行包还包含驱动及其第三方声明。更新依赖后请同步核对本表。
