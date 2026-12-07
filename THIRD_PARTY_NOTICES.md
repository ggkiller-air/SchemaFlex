# Third-Party Notices

This repository contains original SchemaFlex additions and
interfaces for third-party benchmarks. The `LICENSE` file applies only to the
original SchemaFlex contributions. It does not change the terms for the items
below.

## tau2-bench

The tau2 integration targets `sierra-research/tau2-bench` at commit `1746a25db265724f6fed2260934bb67f1514fad7`. Files in
`code/schemaflex/`, `code/adapters/tau2/`, and `scripts/` may import or adapt its public
interfaces. Obtain the benchmark and its data from the upstream project. The
upstream project is licensed under the MIT License, reproduced below.

```
MIT License

Copyright (c) 2025 Sierra Research

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## ToolSandbox

`code/adapters/toolsandbox/` provides integration code for Apple ToolSandbox at commit
`165848b9a78cead7ca7fe7c89c688b58e6501219`; the upstream framework and its
scenario data are not included here. Apple ToolSandbox is distributed under
Apple's license and includes additional third-party notices. Retrieve it from
the upstream repository and comply with its `LICENSE` and `ACKNOWLEDGEMENTS`.
This archive grants no license to the upstream framework or its data.

## SOPBench

`code/adapters/sopbench/` and `code/adapters/sopbench/patches/` contain integration code and a historical patch for SOPBench at commit
`b30bb29`. The upstream framework and task data are not included.

The GitHub **code repository** has no declared license: its repository metadata
reports `license: null`, and no `LICENSE`, `COPYING`, `NOTICE`, or
`ACKNOWLEDGEMENTS` file was present in the Git tree at the pinned revision when
this artifact was prepared. This archive does not assert or grant any license
to that framework. Treat it as unlicensed unless its rights holders provide
written permission or publish applicable terms. Before a public release,
obtain that permission or remove all material that requires it.

The separately hosted Hugging Face **dataset** `Zekunli/SOPBench` declares
`CC-BY-4.0`. That declaration applies to the dataset repository, not
automatically to the GitHub code. If that dataset is obtained or redistributed,
preserve its required attribution and comply with CC BY 4.0.

## ALFWorld and LightWM

The ALFWorld submodule points to upstream commit
`aaba6870f86c5be6a08a491f32a50b906227bc3e`. Obtain its data separately
under the upstream terms. The optional LightWM checkout requires independent
access to its private repository. Its source is not redistributed here.

## Models, APIs, and datasets

Qwen model weights, vLLM, OpenAI-compatible services, benchmark datasets, and
their respective dependencies are not redistributed by this archive. Their
licenses, terms of use, access requirements, and costs remain the user's
responsibility.
