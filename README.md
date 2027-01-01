# Xanylizer

Hướng dẫn cho phiên làm việc và agent nằm trong [WORK_SESSION_GUIDE.md](WORK_SESSION_GUIDE.md). Quy tắc repo nằm trong [AGENTS.md](AGENTS.md).

Xanylizer 4.13.2 cung cấp công cụ phân tích mã nguồn và tra cứu chỉ mục ngữ nghĩa.

## Build và kiểm thử

Cần .NET SDK 9 theo `global.json` và Python 3.11 trở lên.

```powershell
dotnet build Xanylizer.csproj
python -m pip install -r requirements-pattern.txt -r requirements-cpp.txt -r requirements-ios.txt
python -m unittest discover -p "test_*.py"
dotnet pack Xanylizer.csproj -c Release
```

Các kiểm thử tích hợp .NET cần đặt `XANYLIZER_DLL` hoặc `XANYLIZER_TEST_DLL` theo từng kiểm thử. Phân tích iOS đầy đủ cần macOS và Xcode.

# STAR semantic index V2.3

## Index nhiều project

```powershell
xanylizer index-all R:\ --dry-run
xanylizer index-all R:\
xanylizer index-all R:\ --skip-fresh
```

Bỏ đường dẫn sẽ dùng `R:/` trên Windows. Lệnh tìm `.csproj`, `.xcodeproj`,
`platformio.ini` và `compile_commands.json`. Nếu hai tệp C++ cùng thư mục,
PlatformIO được ưu tiên. Thư mục sinh tự động như `bin`, `obj`, `build`,
`node_modules`, `analysis-out` và liên kết thư mục được bỏ qua.
Dùng `--exclude NAME` để bỏ thêm thư mục theo tên.

Mỗi project ghi vào `<thư mục project>/analysis-out/projects/<tên project>/`.
Kết quả thông thường trong `analysis-out/index.json` và AGENTS.md được giữ nguyên.
Báo cáo tổng nằm tại `R:/analysis-out/index-all.json`, log riêng trong
`batch.log` của từng project. Dùng `--report PATH` để đổi nơi lưu báo cáo.

```powershell
xanylizer query status --path R:\TestDb\analysis-out\projects\TestDb.csproj\index.json
```

Lệnh chạy lần lượt và tiếp tục khi project lỗi. Project cần Git và toolchain
tương ứng đã cài đặt, khôi phục dependency. `--skip-fresh` dựa trên trạng thái
Git và hash index, chưa kiểm tra dependency bên ngoài cây nguồn. Có thể chạy
lại không có cờ này để phân tích lại. Kết quả có diagnostics hoặc nguồn chưa
commit được báo cảnh báo trong báo cáo. Kiểm thử Python bằng
`python ./test_index_all.py`.


## Control được tạo ngoài Designer

`designer` dùng Roslyn tìm các biểu thức tạo WinForms Control trong lớp Control/Form
ở ngoài `InitializeComponent`, kể cả `new()`. Báo cáo
`analysis-out/designer/index.json` có `ControlsOutsideInitializeComponent` với
lớp, tệp, dòng, kiểu, biến và phương thức. Kiểm tra `ControlTypeResolved` và
diagnostics trước khi kết luận không có control.

```powershell
xanylizer designer CreateModel.csproj
xanylizer designer-move CreateModel.csproj CreateModel.CreateMode
```

Lệnh chuyển chỉ xem trước khi không có `--apply`. Nếu đủ điều kiện, kết quả
JSON chứa SHA256, danh sách tệp và các câu lệnh sẽ chuyển. Chạy lại với
`--apply` và SHA256 vừa nhận để ghi. Công cụ kiểm tra lại nội dung và biên dịch
trước khi ghi hai tệp.

Hiện hỗ trợ một control thuộc trường riêng, được khởi tạo ngay sau
`InitializeComponent` trong constructor duy nhất, theo sau là các phép gán
literal và `Controls.Add` của form. Tệp Designer.cs phải tồn tại. Control cục
bộ, tạo trong vòng lặp, có sự kiện hoặc phụ thuộc thiết lập lúc chạy cần xem
xét thủ công. Ví dụ một danh sách tạo trong `CreateOptions` có thể phụ thuộc
settings và vòng lặp, giống một kệ được lắp theo kích thước khách chọn.

Sau khi build Xanylizer, chạy kiểm thử tích hợp bằng
`python ./test_designer_controls.py`. Có thể đặt
`XANYLIZER_DLL` để chọn DLL đã build ở cấu hình khác.


## Deepfull 4.12.0

Dùng `xanylizer deepfull BMS.csproj` từ thư mục dự án để phân tích lại toàn bộ.
Có thể bỏ đường dẫn khi thư mục chỉ chứa một dự án. Lệnh cũng nhận
`.xcodeproj`, `platformio.ini` và `compile_commands.json`. Cần Git, Python 3,
toolchain của dự án và các dependency đã được khôi phục.

```powershell
xanylizer deepfull BMS.csproj --target FrmMain
```

Lệnh tắt cache phân tích, tạo lại index và các shard, kiểm tra hash, tạo 64
trang lookup, cập nhật chỉ mục Markdown và quét lỗi mã hóa. Với C#, Roslyn
thu thập diagnostics và dữ liệu Designer từ cùng một compilation.
Báo cáo `analysis-out/deepfull.json` chứa thống kê, trạng thái, diagnostics,
danh sách kiểu cùng đường dẫn shard, thông tin kế thừa và khả năng của CLI.
Dùng `--target` để lấy thêm search, symbol, members, inheritance, refs, calls,
đoạn source và quy tắc phù hợp. Chỉ chia sẻ báo cáo sau khi kiểm tra dữ liệu
dự án và source trong đó.

Chỉ cache riêng của Xanylizer liên quan đến dự án được dọn sau khi tạo
thành công. Lệnh giữ nguyên NuGet, bin, obj, source và AGENTS.md. Lỗi xuất
index hoặc kiểm tra hash sẽ khôi phục kết quả trước. Nếu Git có thay đổi,
xem `status.reasons` trong báo cáo. `dirty_source` vẫn cho phép xuất kết quả
nhưng không xác nhận index khớp với commit. Trạng thái context được báo riêng.
Dùng `xanylizer deepfull --help` để xem cú pháp.

## Lệnh Python cho Cloud và Local

Đọc các dòng khai báo theo symbol ID từ index V2 bằng lệnh sau.

```powershell
python xanylizer.py query source 'Star.xGrid#0' --path analysis-out/index.json --limit 20
```

`--source-root` cho phép chỉ định thư mục source khi index đã được sao chép.
Kết quả giữ nguyên dòng, chuẩn hóa dấu xuống dòng và báo khi thiếu span hoặc tệp.
Độ mới của source cần được kiểm tra riêng bằng `query status`.

Truy vấn phụ thuộc giữa các type bằng tên đầy đủ trong index V2.

```powershell
python xanylizer.py query dependencies Star.xGrid --path analysis-out/index.json --direction out --depth 2 --limit 20
```

`--direction in` tìm các type tham chiếu đến type đã chọn. Mỗi cạnh có loại
tham chiếu, số lượng và một vị trí mẫu. Type ngoài index được báo và không được
duyệt tiếp. `--limit 0` bỏ giới hạn số cạnh. Kiểm tra `query status` trước khi
dùng kết quả làm bằng chứng thay đổi source.

### Cú pháp C# bằng Python

```powershell
python -m pip install -r requirements-pattern.txt
python xanylizer.py syntax Program.cs --kind method --limit 20
```

`csharp_syntax.analyze(raw_bytes)` đọc UTF-8 và UTF-16 có BOM. Span dùng byte
offset từ 0, điểm kết thúc loại trừ, dòng từ 1 và cột tính bằng byte từ 0.
`parse_ok` phản ánh lỗi cú pháp mà Tree-sitter phát hiện. Kết quả chưa phân giải
symbol và chưa đánh giá điều kiện tiền xử lý. Lệnh trả mã lỗi khi parser báo lỗi.

Đối chiếu vị trí khai báo với một kiểu trong index V2 bằng lệnh
`python tools/compare-csharp-syntax.py INDEX TYPE --source-root ROOT`.
Nguồn phải cùng phiên bản với index. Kết quả chỉ kiểm tra vị trí khai báo.

Để xem khai báo project và dấu vân tay assembly cục bộ

```powershell
python xanylizer.py project-evidence Xanylizer.csproj --root .
```

Có thể thêm `--assembly PATH`. Kết quả giữ điều kiện MSBuild ở dạng khai báo và
chưa đánh giá import, thuộc tính, glob hoặc dependency. Thêm `--root` để giới hạn
vùng đọc khi tham chiếu nằm ngoài thư mục project.

Thêm `--evaluated msbuild.json` để nhập kết quả MSBuild đã xuất bằng
`-getProperty` và `-getItem`. Cần có `MSBuildProjectFullPath` trong kết quả.
Xem [PYTHON_MIGRATION.md](PYTHON_MIGRATION.md) để biết lệnh xuất và giới hạn.

Để lập danh mục khai báo kiểu từ danh sách Compile đã xuất

```powershell
python xanylizer.py type-catalog Xanylizer.csproj --evaluated msbuild.json
```

Dùng `--type` để lọc theo khóa kiểu. Danh mục giữ vị trí và arity, báo tệp thiếu
hoặc nhánh tiền xử lý chưa đọc được. Kết quả chưa phân giải symbol.

Thêm `--configured` khi bản xuất MSBuild có `DefineConstants` để chọn nhánh
`#if` theo cấu hình. Xem giới hạn và cách xuất trong PYTHON_MIGRATION.md.

Để xem các tên kiểu có thể khớp với khai báo, gồm cả danh sách kế thừa

```powershell
python xanylizer.py type-uses Xanylizer.csproj --evaluated msbuild.json --bases
```

Bỏ `--bases` để xem các vị trí dùng kiểu được hỗ trợ. Kết quả ghép tên và arity,
chưa kiểm tra phạm vi, alias, accessibility hoặc binding.

Thêm `--configured --aliases` để xem gợi ý using alias theo cấu hình và phạm vi
trong tệp. Gợi ý chưa xác nhận binding với compiler.
Thêm `--scopes` để xem các khai báo trực tiếp trong kiểu và namespace bao ngoài.
Truyền `--index analysis-out/index.json` để dùng symbol biên dịch và kiểm tra
hash nguồn từ index Roslyn mới.

Để tra symbol tại một vị trí trong shard V2

```powershell
python xanylizer.py query at Namespace.Type --path analysis-out/index.json --file src/File.cs --line 12 --column 8
```

Dòng và cột UTF-16 bắt đầu từ 1. Lệnh chỉ tra shard của kiểu đã chỉ định.
Xem `tools/compare-csharp-bases.py` để đối chiếu tên kiểu kế thừa với index.

Để xem các overload ứng viên trong cùng kiểu

```powershell
python xanylizer.py method-candidates Xanylizer.csproj --evaluated msbuild.json --owner Namespace.Type
```

`tools/compare-csharp-methods.py` kiểm tra ứng viên có chứa khai báo Roslyn đã
chọn hay không. Kết quả chưa chọn overload theo kiểu đối số.

Để xem các tham chiếu tham số theo cú pháp

```powershell
python xanylizer.py parameter-refs Xanylizer.csproj --evaluated msbuild.json --owner Namespace.Type
```

`tools/compare-csharp-parameters.py` đối chiếu vị trí khai báo với index Roslyn.
Lambda, hàm lồng và ngữ cảnh chưa hỗ trợ được bỏ qua.

Để xem trước tên đối số cho các lời gọi `this` có ứng viên kiểu nguyên thủy phù hợp

```powershell
python xanylizer.py named-preview Xanylizer.csproj --evaluated msbuild.json --file Program.cs --diff
```

Lệnh chỉ xuất bản xem trước và SHA-256 của tệp, không ghi mã nguồn. Kết quả chưa
được xác nhận bằng binding của trình biên dịch. Dùng `replace --named-arguments`
khi cần chỉnh sửa có kiểm tra bằng Roslyn.

Xem trước có giới hạn từ index Python Syntax V2 đã được tạo và còn mới:

```powershell
python xanylizer.py named-preview PROJECT.csproj --evaluated msbuild.json --file FILE.cs --syntax-index analysis-out/python-syntax/index.json --diff
```

Chỉ hỗ trợ lời gọi trực tiếp qua tham số có kiểu source rõ ràng và các đối số
nguyên thủy khớp chính xác với chữ ký public bắt buộc. Hỗ trợ thêm lớp
source static cùng namespace khi chỉ một overload có đúng số tham số
và kiểu đối số nguyên thủy khớp chính xác. Kết quả vẫn là gợi ý,
không xác nhận binding của trình biên dịch và không dùng để apply mã nguồn.

Để xem trước một số trường hợp bỏ `RuntimeHelpers.GetObjectValue`

```powershell
python xanylizer.py safe-cast-preview Xanylizer.csproj --evaluated msbuild.json --index analysis-out/index.json --file Program.cs --diff
```

Lệnh cần index Roslyn còn mới. Nó chỉ xem trước phép ép sang `string` với
đối số `object` là tham số hoặc biến cục bộ đã đối chiếu. Lệnh không ghi tệp.

Để tìm control được tạo ngoài `InitializeComponent`

```powershell
python xanylizer.py designer-scan Demo.csproj --evaluated msbuild.json --index analysis-out/index.json --file Form.cs
python xanylizer.py designer-scan Demo.csproj --evaluated msbuild.json --python-ancestry --file Form.cs
```

Lệnh đối chiếu constructor và cây kế thừa trong index Roslyn. Hãy tạo lại index
để có `TypeBases` cho các kiểu thư viện. Các kiểu chưa xác định được chuỗi
kế thừa được ghi trong `unresolved`. Bỏ `--file` để quét cả project.
Lệnh chỉ đọc. `designer-move` vẫn cần Roslyn để kiểm tra và áp dụng thay đổi.

Để chuyển một control bằng Python, tạo lại index C# rồi xuất các mục MSBuild
vào thư mục `analysis-out`. Ví dụ trong PowerShell

```powershell
xanylizer Demo.csproj index
dotnet msbuild Demo.csproj -nologo '-getProperty:MSBuildProjectFullPath,TargetFramework' '-getItem:Compile' | Set-Content -Encoding utf8 analysis-out/msbuild.json
xanylizer designer-move-python Demo.csproj --evaluated analysis-out/msbuild.json --index analysis-out/index.json --form Demo.Form
```

Lệnh trả về `SHA256` sau khi kiểm tra biên dịch. Chạy lại với `--apply SHA256`
để ghi hai tệp. Dự án phải có hai partial class, một constructor rỗng tham số
và một chuỗi tạo control, gán thuộc tính literal, gọi `Controls.Add`.
Python cần index còn mới, mã nguồn đã được Git theo dõi và .NET để xác minh.
Khi chạy trực tiếp bằng Python, truyền thêm `--validator-dll` trỏ tới
`Xanylizer.dll`. Lệnh `designer-move` hiện có vẫn khả dụng.

Xem [PYTHON_MIGRATION.md](PYTHON_MIGRATION.md) cho danh mục chức năng, phạm vi
Python hiện tại và các bước kiểm chứng còn lại. `projects` và `project-info`
chạy trực tiếp bằng Python để tìm project và kiểm tra index hiện có.

Để tìm tệp nguồn ứng viên, dùng `files . --suffix .cs`. Lệnh tuân theo Git
ignore khi có Git và dùng hệ thống tệp khi không có Git. Danh sách này không
thay thế các mục Compile đã được MSBuild đánh giá.

Chạy `python ./xanylizer.py` kèm một trong các lệnh sau.

| Lệnh | Mục đích |
| --- | --- |
| `query` | Tra cứu và tạo lại bảng lookup từ index có sẵn |
| `context`, `capabilities` | Thu thập ngữ cảnh và xem các thao tác được hỗ trợ |
| `align` | Căn cột C# theo nhóm dòng liên tiếp |
| `replace` | [Tìm và thay thế C# theo mẫu](REPLACE.md) |
| `literal` | Xem trước và áp dụng thay đổi văn bản theo kế hoạch JSON |
| `codex-audit` | Phân tích token và tool usage từ session logs Codex local |

### Codex Token Audit

Lệnh chỉ đọc `CODEX_HOME/sessions/*.jsonl` (mặc định là `~/.codex/sessions`) và không in
prompt, secret hoặc toàn bộ log. `payload.usage` được cộng một lần cho mỗi usage event;
event tích lũy chỉ dùng delta khi không có usage trực tiếp. Byte tool output không phải token.

```powershell
xanylizer codex-audit
xanylizer codex-audit --session latest
xanylizer codex-audit --days 7
xanylizer codex-audit --causes
xanylizer codex-audit --recommend
xanylizer codex-audit --days 7 --causes --recommend
xanylizer codex-audit --session latest --json
xanylizer codex-audit --session latest --detail
xanylizer codex-audit --compare PREVIOUS CURRENT --json
```

Thêm `--json` hoặc `--format json` để Codex đọc báo cáo máy. Khi log thiếu trường,
báo cáo ghi `unknown`; báo cáo gồm input/cached/uncached/reasoning, status command,
thống kê từng session, fingerprint command lặp và nguyên nhân xếp hạng. `--detail`
chỉ trả vị trí log, số dòng, loại event và kích thước output; fingerprint không chứa command raw.

`context` file query mặc định chỉ trả metadata (`path`, `start`, `end`, `total_lines`).
Thêm `"include_source": true` để nhận source; dùng `--limit` và `--offset` để giới hạn
dòng. Mặc định giới hạn 20 dòng hoặc mục kết quả; dùng `--limit 0` khi thật sự cần toàn bộ.
Context mặc định có budget 4.000 token ước lượng. Dùng `--limit 0` không kèm `--budget`
chỉ khi thật sự cần toàn bộ context. Khi source bị giới hạn, output giữ `truncated: true`
và mục `omitted`.

Hai lệnh `align` và `replace` cần cài `requirements-pattern.txt`. Phân tích ngữ nghĩa
C# mới và biên dịch vẫn dùng Roslyn trên máy có .NET SDK.

## Căn cột C# tự động

Dùng Python 3.11 trở lên từ thư mục gốc repo. Lệnh sau chỉ xem diff.

```powershell
& {
    $ErrorActionPreference = 'Stop'
    python -m pip install -r ./requirements-pattern.txt
    if ($LASTEXITCODE -ne 0) { throw 'Install failed' }
    python ./xanylizer.py align --file src/Presentation/WinForms/MyControl/BaseControl/CustomControl/MultiCurency.cs --preview
    if ($LASTEXITCODE -ne 0) { throw 'Preview failed' }
}
```

Có thể lặp lại `--file`. Từ 4.11.2, khi thư mục gốc có một dự án
MSBuild kiểu cũ liệt kê tệp Compile rõ ràng như Star.csproj, mặc định chỉ xử lý
các tệp C# được Git theo dõi trong danh sách đó, kể cả Designer.
Dùng `--all-tracked` để quét cả tệp ngoài dự án. Với SDK, mẫu đường dẫn động,
điều kiện trên Compile hoặc nhiều dự án, mặc định quét các tệp C# Git theo dõi.
Công cụ không đánh giá MSBuild hoặc các tệp import. Sau khi xem diff, thay `--preview` bằng dòng `--apply` kèm
mã SHA-256 vừa in. Nếu nội dung thay đổi, hãy xem lại diff mới. Khi không còn
thay đổi, lệnh trả về số tệp bằng 0. Xanylizer.Tool 4.11.1 hỗ trợ cùng cú pháp
qua `xanylizer align`. Cloud dùng trực tiếp các tệp xanylizer.py, align.py,
replace_pattern.py, replace_code.py và hai gói trong requirements-pattern.txt.
Có thể chọn thư mục bằng `--root`. Không cần index hoặc .NET để chạy Python.

Các dòng liên tiếp cùng phạm vi, cùng loại và cùng thụt lề được căn lần lượt
theo dấu gán, mũi tên và chú thích cuối dòng. Dòng trống chia nhóm.
Hỗ trợ biến, field, property, enum, object initializer, biểu thức lambda,
thành viên dạng biểu thức và nhánh switch. Bỏ qua khai báo nhiều biến cùng dòng.
Nội dung chuỗi và chú thích được giữ nguyên. Khoảng cách tab mặc định là 4 cột,
có thể đổi bằng `--tab-size`. Chỉ xử lý UTF-8, giữ BOM và xuống dòng.
Nếu có lỗi phân tích cú pháp, lệnh dừng trước khi ghi.

## JSON UTF-8 và bảng chuỗi

Từ bản 4.10.21, index được ghi dưới dạng JSON UTF-8 dùng cho tệp dữ liệu độc lập.
Không chèn trực tiếp JSON vào HTML hoặc JavaScript. Trong manifest Format 2 Revision 3,
BaseId, InterfaceIds và OwnerId trỏ vào TypeNames, bắt đầu từ 0. Giá trị null biểu thị
không có kiểu tương ứng. Tên kiểu, đường dẫn và SHA-256 vẫn giữ nguyên dạng chuỗi.

Mỗi trang lookup phiên bản 2 có bảng strings riêng. Ở cột 0, 2 và 3 của từng dòng
symbols hoặc vi, số nguyên là chỉ số vào strings, chuỗi là giá trị trực tiếp.
Cột 4 dùng 0 hoặc 1 cho cờ extension. Dùng query_index.py cùng phiên bản với index.
Trình đọc mới hỗ trợ cả trang phiên bản 1 và manifest cũ. Sau khi cập nhật công cụ,
chạy lại index để áp dụng UTF-8 cho các tệp trong types. Chỉ chạy build-lookup
sẽ giữ nguyên manifest và các tệp types.

## Tra cứu tiếng Việt

Chạy từ thư mục gốc sau khi cập nhật chỉ mục.

```powershell
python ./query_index.py tim "kiểm tra phòng trống" --detail
python ./query_index.py tim "nho hon"
python ./query_index.py tim "đã chọn" --kind Field
python ./query_index.py lookup "nhỏ hơn" --vi --kind Method
```

Lệnh `tim` mặc định tìm method và in tiếng Việt. Dùng `lookup --vi` để nhận JSON
hoặc `lookup-path --vi` để lấy đường dẫn trang GitHub. Chế độ này bỏ qua dấu,
hoa thường, khoảng trắng và gạch dưới, đồng thời coi đ và d là tương đương.
Tên trùng chính tả được ưu tiên. Khi có nhiều cách viết và không có tên trùng
chính tả, JSON trả về `ambiguous=true` với tổng của mọi kết quả. Xem từng dòng
hoặc nhập tên chính xác trước khi sửa. Không tự dịch tên tiếng Việt sang tiếng Anh.
Chạy `python ./query_index.py build-lookup` nếu trang cũ thiếu dữ liệu tiếng Việt.

## Fast exact lookup

Run `xanylizer query lookup Save --kind Method` for all owners and overloads.
Use a bare name without parentheses for all signatures, or quote an exact signature.
Add `--extension` for extension methods only, `--detail` for counts by source file,
and `--limit 0` for all rows. Totals include every matching row across pages.
A zero-reference declaration has an item. A missing name has zero items.
References include non-call uses. File counts are unions across selected symbols.

The same commands work with `python ./query_index.py` in place of
`xanylizer query`. Python 3 builds the 64 lookup pages after indexing.
Run `xanylizer query build-lookup` to regenerate from an existing V2 index.
Use `xanylizer query lookup-path Save` to find the one page needed on GitHub.
Download it under its original path and run lookup. Each page includes the source
commit and diagnostics. A local manifest must match its SHA-256. Always check source
freshness separately for current counts or edits. A page alone describes a snapshot.
Repeated queries in one Python process cache up to 16 pages, invalidated on file changes.

### Python FindUsage (exact indexed symbol)

```sh
python xanylizer.py findusage 'Star.Connection.xColumn.Name' --path analysis-out/python-syntax/index.json
python xanylizer.py findusage 'Star.Connection.xColumn.Name' --kind Write --limit 20 --path analysis-out/python-syntax/index.json
python query_index.py findusage 'Namespace.Type.Method(int)' --path analysis-out/python-syntax/index.json
```

Use the exact qualified name/signature as stored in the index, or its snapshot-local
`Type#number`. Ambiguous overloads return candidate IDs, without merging usages.
`--kind Read/Write/ReadWrite/Invocation` accepts matching Python and Roslyn kind
names; the output preserves the original kind and a normalized operation. A resolved
symbol with zero indexed references is different from `not_found`. Positions are
paged with `--limit` and `--offset` (zero limit means all). FindUsage only opens the
manifest and the hash-verified owning type shard; it does not open C# source or run
Roslyn. The Python API `Index(path).findusage(target)` caches bounded per-type
postings for repeated queries in a long-lived agent process. The response includes
the index digest, commit, analysis level and unverified source freshness. Python
inferred references may still be incomplete; check `status` before trusting the
current source, and reopen the session after rebuilding the index.

### Batch exact FindUsage for agents

For multiple members in one snapshot, avoid starting Python once per symbol.
Pass an ordered JSON array of request objects to one process:

```json
[
  {"target": "Star.Connection.xColumn.Name", "kind": "Write", "limit": 20},
  {"target": "Namespace.Type.Method(int)", "offset": 10, "limit": 10}
]
```

```sh
python xanylizer.py findusage-batch requests.json --path analysis-out/python-syntax/index.json
python query_index.py findusage-batch - --path analysis-out/python-syntax/index.json < requests.json
```

Each request uses the same exact target, pagination and kind rules as FindUsage.
The returned JSON array is in request order; each successful item is the
unchanged single FindUsage response, including ambiguous/not-found statuses and
unverified source freshness. Invalid individual requests produce an explicit
`status: error` item with its zero-based request index; the process returns exit
code 1 if any request failed. Invalid batch JSON or a non-array input is rejected.
The batch reuses one read-only index session and its bounded shard cache; no
source files are scanned and no compiler is invoked. For freshness, check
`status` separately just as for a single FindUsage query.

### Structural evidence for missing C# references

After producing fresh Python and Roslyn indexes for the same project and
compiler inputs, use the comparison tool to save an optional compact sidecar:

```sh
python tools/compare-csharp-syntax-index.py analysis-out/python-syntax/index.json analysis-out/index.json --structure-output missing-structure.json
python xanylizer.py structural-query missing-structure.json --argument-min 0 --argument-max 5 --expression member --identifier '^Name$'
python xanylizer.py structural-query missing-structure.json --statement foreach_statement --type-mode implicit --limit 5
```

The sidecar contains one row per distinct missed position/operation, with exact
Roslyn target(s) and five syntax facets: Argument, Expression, Identifier,
Statement and Type. It includes unmatched and unsupported anchors rather than
guessing. Queries return groups and representative positions; `--group-limit`
and `--limit` bound the output (zero returns all). Filter by argument/statement
count, receiver form/kind, name regex, scope, declared type/mode/category or
exact Roslyn target owner. Candidate declaration types are lexical evidence only;
no inferred subtype, overload or semantic identity is asserted by this sidecar.
Generation verifies source hashes and parses only files containing misses;
queries only read the sidecar. Generation is opt-in and does not affect normal
index time or existing index files. The output must be a new file.

### Optional persistent syntax file models

```sh
python xanylizer.py index MyProject.csproj --engine python --replace --model-cache analysis-out/file-models.sqlite
```

This opt-in cache stores compact per-file declaration models, keyed by exact
source bytes, configured projection and parser/analyzer fingerprint. Unchanged
files reuse their declaration model; changed source or relevant preprocessor
projection invalidates the affected file's entry. The generated index reports
`PythonFileModelCache` hits, misses and writes. The cache belongs to one project
and is kept outside the published Python index folder. Current builds still
parse trees and rebind semantic candidates across all files, so this is not
incremental semantic indexing and is not enabled by default. Benchmark your
project before enabling it for speed: the small warm synthetic benchmark
was not faster despite identical output and a cache hit.

The same opt-in database also stores decoded CLR reference metadata when
MSBuild evidence supplies `ReferencePath`. Each assembly entry is keyed by
its verified SHA-256, exact selected member-name set and decoder fingerprint.
DLLs are still opened, PE-checked and hashed; aliases, duplicate types and
incomplete extension inventories retain their normal semantics. A missing,
invalid or corrupt entry is decoded anew. `PythonAssemblyMetadataCache`
reports hits, misses and writes. No source binding results are cached.
Keep this derived cache local and trusted, like the existing syntax-model
database. Its payload digest detects accidental corruption, not adversarial
forgery of a valid payload; do not reuse someone else's cache database.

The optional whole-project verifier can use the same model cache across
repeated checks of the same local checkout:

```sh
python tools/verify-csharp-project.py --dll bin/Release/net9.0/Xanylizer.dll --project MyProject.csproj --model-cache ../my-project-models.sqlite
```

Use a cache file outside the target project checkout, since the verifier still
requires a clean checkout and a new `analysis-out` directory. Each verification
still rebuilds the Python semantic references. With only the model cache, Roslyn runs independently.
The summary reports Python syntax/assembly cache counters and Python build time
when this option is used.

For repeated comparisons at the same exact source commit and absolute compiler
paths, opt in to a trusted immutable Roslyn oracle as well:

```sh
python tools/verify-csharp-project.py --dll bin/Release/net9.0/Xanylizer.dll --project MyProject.csproj --oracle-cache ../my-project-oracles --model-cache ../my-project-models.sqlite
```

Use a dedicated oracle directory outside the target checkout and its parents,
separate from the SQLite model cache. MSBuild still evaluates/builds inputs,
source/reference/analyzer files are hashed, and C# independently verifies
compilation identity, manifest and shards. Changed or corrupt oracle evidence
falls back to a full Roslyn index. The summary reports `roslyn_oracle_cache`
as `full` or `reused`; `roslyn_cli_seconds` includes compiler identity
verification. Both options are opt-in; omit both for the original verifier.

Keep the project, SDK/configuration, analyzer DLL and absolute cache paths fixed
for a controlled comparison. Move each generated `analysis-out` outside the
checkout before the next run. Compare baseline, cold-cache and warm-cache
semantic manifests/shards and compiler input/reference comparison reports
before interpreting timings. The optional `test_verifier_combined_cache.py`
exercises this procedure using `XANYLIZER_TEST_DLL`.


### Python-only structural candidate database (no Roslyn query/build)

With a fresh Python C# index built by the current version (which records
evaluated preprocessor symbols), optionally build a searchable SQLite sidecar:

```sh
python xanylizer.py candidate-build analysis-out/python-syntax/index.json --output analysis-out/candidates.sqlite
python xanylizer.py candidate-query analysis-out/candidates.sqlite --name NotNull --binding-status unbound_candidate --operation Invocation --limit 10
python xanylizer.py candidate-query analysis-out/candidates.sqlite --identifier '^Name$' --expression member --type-mode implicit --statement foreach_statement
```

The installed tool also forwards these commands directly, e.g.
`xanylizer candidate-query analysis-out/candidates.sqlite --name NotNull` and
`xanylizer findusage ...`. The actual indexing/query engine remains Python.

The build parses verified source files once and stores source-name invocation,
field/property access and indexer candidates with the five structural facets.
Explicit conditional member calls (`callback?.Invoke(...)`) are also kept even
if that name has no indexed method declaration yet; they remain unbound unless
there is an exact inferred reference at the same name, position and operation.
Exact `--name` lookup uses a SQLite index; all queries are read-only and do not
read source or run Roslyn. Filter by operation, receiver, argument and statement
counts, name regex, scope, declared type/mode/category, file and binding status.
`indexed_inferred` means an existing Python reference to the candidate name;
`unbound_candidate` is not a confirmed semantic miss (it can be an external
same-name member, dynamic call or unsupported syntax); `lexical_local_candidate`
means possible lexical local/parameter evidence. Overlapping indexer/receiver
positions keep distinct candidate names. `--unbound-only` excludes already
indexed candidates when building. The output must be a new file outside the
Python index directory. It is a snapshot, not an automatically updated semantic
model; rebuild the optional sidecar when the source index changes. Use the
Roslyn comparison sidecar for **confirmed** missing source member positions.
Run `python tools/benchmark-candidate-query.py analysis-out/candidates.sqlite NotNull`
to compare indexed exact-name query latency with a loaded flat scan.

Roslyn remains the semantic engine. From the repository root:

    python ./query_index.py status
    python ./query_index.py stats
    python ./query_index.py members DataEngine
    python ./query_index.py refs xGrid.DDE --group file --limit 10
    python ./query_index.py refs xGrid.DDE --kind Write --detail
    python ./query_index.py calls DataEngine.Save
    python ./query_index.py inheritance ON
    xanylizer query --derived-from KingStar.Connection.ON
    xanylizer query --derived-from KingStar.Connection.ON --transitive --limit 0
    python ./query_index.py search BindGrid
    python ./query_index.py symbol DataEngine.Table
    python ./query_index.py typed Table --kind Field --detail
    python ./query_index.py typed Table --kind Property --detail
    python ./query_index.py members DataEngine --detail
    python ./query_index.py diagnostics

The query tool also reads V2.0, Format 1 and references.json. V2.1 keeps Format=2 and adds Revision=1. status requests regeneration for older revisions. Use --path to select another report.
`--derived-from` returns direct descendants with declaration files. Use `--transitive` for indirect descendants and `--include-interfaces` for implementations. Short names can match multiple roots. Revision 4 stores declaration paths in the manifest, so this query does not open type shards. Older V2 indexes open only shards for the returned page. Use `--limit` and `--offset` to page results.
V2 symbol IDs are snapshot-local Type#number; do not persist them across index builds.

## Generate and publish (Windows)

Commit source changes first and restore the project dependencies. From the project directory, run the script in the Xanylizer checkout with the project path:

    powershell -NoProfile -File R:\xanylizer\tools\Publish-Index.ps1 -Project R:\Star\Star.csproj

The script verifies the committed source fingerprint and shard hashes, regenerates if needed,
rejects compiler/workspace errors, commits generated index files only and pushes. Use -NoPush to skip pushing.
If generation reports diagnostics, inspect them from the project directory with `xanylizer query diagnostics`.
No Git hook is installed. The script does not commit source changes or alter Git settings.

Indexing leaves AGENTS.md unchanged by default. To explicitly enable the generated Xanylizer section for an invocation, set `XANYLIZER_UPDATE_AGENTS=1` in the environment. Deepfull and index-all runs still leave it unchanged.

## Format
- analysis-out/index.json: manifest, source/compilation fingerprints, diagnostics, counts, type-to-shard mapping and SHA256 per shard.
- analysis-out/types/: one deterministic JSON shard per type, including partials. A global shard covers symbols with no containing type.
- Files/Types are local string tables. Member name beginning with a dot is relative to the shard Type.
- Local member IDs >= 0, foreign IDs are -1-index into Foreign; null denotes no owner.
- References row: [target, file, line, column, owner, kind]. Internal edges once; cross-type edges in both endpoint shards.
- Declaration line/column and reference positions are 1-based. References include only explicit source-bound symbols supported by the existing Roslyn scanner.
- SourceFingerprint hashes committed Git tree entries for the STAR compilation sources, project/config, tracked dependencies and analyzer. It is independent of index-only commits.
- CompilationFingerprint separately hashes actual parsed source and resolved assembly bytes at generation. status validates tracked inputs, dirty source, diagnostics and shard hashes, but does not re-resolve installed NuGet/framework assemblies. Regenerate after changing local dependencies or SDK.
- A compiler-error index is available for diagnosis but must not be treated as exhaustive or published by the publish script.
- Exact qualification avoids scanning unrelated shards. Global search can scan all shards inside Python; only bounded results go to the Agent. Use --detail/--limit/--offset and fully qualified names when appropriate.

## V2.1 metadata
- Members preserve their first three V2 columns, then add [ValueTypeId, Flags, ContainingMember, OverrideId, ImplementsIds, TypeKindId]. Strings is the per-shard string table for declared/return types (including nullable annotations when available), override/interface member names and type kinds. Null means unavailable/not applicable. Flags are documented in the manifest.
- ContainingMember uses the same local/foreign endpoint convention as References. Override/Implements record Roslyn original-definition display names, including external base/interface declarations. Implementation relations are attached to source members, not duplicated on every derived type; names are display identities rather than assembly-qualified symbol keys.
- typed matches a declared type by exact or qualified suffix (ignores a trailing nullable marker); it does not match generic type arguments or test assignability. symbol retrieves a member and metadata without reference rows. members --detail includes metadata. Accessor-level visibility is available by querying the getter/setter symbol when indexed.
- Unresolved lists candidate-bearing nodes with file, line, column, reason and candidate names. It does not enumerate every dynamic, reflection, implicit or zero-candidate reference. Generic constraints, external calls and complete dispatch graphs remain outside this revision.

## Install as a reusable .NET 9 global tool (2.2)

From the STAR repository root:

    dotnet pack ./Xanylizer.csproj -c Release -o tools/packages
    dotnet tool install --global Xanylizer.Tool --add-source ./tools/packages --version 2.2.3

For an existing installation use dotnet tool update instead of install.

In another committed Git project, restore dependencies first. Install the SDK/reference assemblies required by that project. Python is required for query commands.

    cd C:\\Users\\Phan_\\Code\\testdb
    dotnet restore
    xanylizer index
    xanylizer query stats
    xanylizer query refs Customer.Save
    xanylizer query status

Or specify the project: xanylizer index C:\\path\\Project.csproj. The old project-first syntax remains supported. Index output is in the selected project directory, so run query there or pass --path. An external dotnet msbuild design-time compilation supplies compiler arguments to Roslyn. Indexing currently covers the selected project, not a merged solution-wide graph. Commit source before indexing; the new fingerprint includes tracked files under the project directory except analysis-out. Existing legacy indexes remain readable. STAR's existing publish script remains available. This version requires local build/validation before use.

## Automatic agent instructions (2.2.1)

After a successful index command, Xanylizer creates or updates one compact marked instruction block in AGENTS.md beside the selected project, specific to the indexed language and project. Unchanged blocks are not rewritten. Existing unmarked STAR instructions are left untouched to avoid overwriting user-authored rules. Malformed markers are reported without editing the file. The project-tree-v2 fingerprint excludes this AGENTS.md and analysis-out so adding or committing agent documentation does not invalidate the semantic index. Older fingerprint modes remain readable. Commit the generated AGENTS.md separately or with the index.

## Project loader (2.2.3)

MSBuild runs in a separate process from the .NET 9 analyzer to avoid BuildHost assembly conflicts. The loader requests CscCommandLineArgs using Compile with SkipCompilerExecution and ProvideCommandLineArgs, then constructs a Roslyn AdhocWorkspace via CommandLineProject. It uses the SDK selected by the target project directory. Restore dependencies first; referenced project binaries may require a build. Multi-target projects currently use the first declared framework. Projects requiring newer C# language features, special build tasks or source generators may require additional validation. This release has not been built or tested on Windows yet.

## iOS syntax index (2.3.0)

Install Python dependencies with `python -m pip install -r ./requirements-ios.txt`.
Pack/install the 2.3.0 tool as above (replace the version). From a committed Git
repository containing one .xcodeproj, run `xanylizer index`, or pass its path
explicitly. Use the same query commands and V2.1 shard format.

iOS uses Tree-sitter, not Roslyn or Xcode. The initial engine scans tracked
Swift, Objective-C and header files outside Pods/Carthage/build. It indexes
syntax declarations and reports spelling candidates as unresolved; it deliberately
does not emit semantic references or call edges. Empty refs/calls do not establish
absence of usage. Target membership, overload resolution, SDK types, bridging,
inheritance and dispatch are not resolved. Check source. Parser errors are
reported as diagnostics. The manifest records Engine and AnalysisLevel.

### iOS 2.3.1
Objective-C declaration/implementation entries merge by owner, selector and method polarity. Parser diagnostics include error locations and excerpts. Syntax-only status separates source freshness from analysis completeness. Some explicit qualified spelling candidates are narrowed; references and calls remain unresolved. Objective-C superclass/protocol and some declared types are extracted syntactically, not validated against the SDK. Swift overload identity and bridging remain incomplete.

### iOS 2.3.3
Parser-only normalization handles selected Apple enum and nullability macros without changing source offsets. Candidate narrowing supports explicit Objective-C receivers, declared singleton return types, and Swift @objc type aliases. This is still syntax-only; no semantic reference edges are emitted.

### iOS 2.4.0
Selected Apple typedef enum macros are normalized without the typedef wrapper. Unique receiver-qualified syntax candidates in expression nodes are indexed with separate SyntaxReference/SyntaxInvocation kinds; these are inferred, not compiler-bound. Query refs/calls identifies syntax confidence. Ambiguous or unsupported uses remain unresolved. C# kind IDs and schema remain unchanged.

### iOS 2.5.0
Adds self/super receiver candidates, direct AST selector labels for multi-argument Objective-C calls, basic Objective-C property types and Swift declared conformances (known local class bases distinguished). Escaped CRLF in Objective-C strings is normalized for parser input only. SDK conformances, local variable types, overload dispatch and Swift keyword argument parser errors remain incomplete. All graph edges remain inferred.

### iOS 2.6.0
Adds scoped simple local/parameter receiver types, basic Swift overload narrowing by argument labels and simple literal types, and explicit Swift @objc selector aliases. Local type metadata uses existing Local/ContainingMember fields. All results remain inferred; complex generics, implicit imports, compiler overload ranking, dynamic dispatch and complete cross-language semantic binding require Apple compiler/index data. No Xcode build is performed by this Windows syntax engine.

## macOS and Linux (2.6.1)

The CLI uses .NET 9, Git and Python 3. Python defaults to `python` on Windows and `python3` on macOS/Linux. Set `XANYLIZER_PYTHON` to an executable path to use a virtual environment or another Python installation.

On macOS, from the STAR repository root with the .NET 9 SDK installed:

```sh
python3 -m venv "$HOME/.xanylizer-venv"
"$HOME/.xanylizer-venv/bin/python" -m pip install -r ./requirements-ios.txt
export XANYLIZER_PYTHON="$HOME/.xanylizer-venv/bin/python"
export PATH="$HOME/.dotnet/tools:$PATH"
dotnet pack ./Xanylizer.csproj -c Release -o tools/packages
dotnet tool update --global Xanylizer.Tool --add-source ./tools/packages --version 2.6.1
```

From a committed target Git repository containing one .xcodeproj, run `xanylizer index` and `xanylizer query status`. The iOS backend remains Tree-sitter syntax analysis; Xcode is not required. Compiler-grade iOS analysis is not implemented by this release. Windows-specific target projects may require Windows to resolve their dependencies. The PowerShell publishing script is not required for indexing or querying on macOS. macOS runtime validation is pending.

### iOS 3.0.0 (optional LSP enrichment)
Uses an independent standard-library JSON-RPC client following the same LSP lifecycle as SolidLSP. Automatically discovers sourcekit-lsp and clangd on PATH. Clangd requires compile_commands.json or compile_flags.txt at the project root. Definition requests confirm existing candidate locations only when the returned declaration matches exactly one indexed symbol. LspDefinition is a separate reference kind; it does not establish a call role. Hybrid remains incomplete. Tree-sitter is the fallback. Set XANYLIZER_LSP=off to disable, XANYLIZER_LSP_MAX_REQUESTS (default 1000) and XANYLIZER_LSP_TIMEOUT (default 15 seconds). Windows cannot supply the official iOS SDK. Incremental semantic indexing, complete compiler symbol import and cross-language dispatch are not implemented.

### iOS 4.0.0
On macOS, reads the Xcode compiler IndexStore directly using the installed libIndexStore.dylib. Prefers .derived-device/Index.noindex/DataStore then .derived/Index.noindex/DataStore; XANYLIZER_INDEXSTORE selects a path or off. Rebuild before indexing: this reader does not independently establish index freshness. USRs identify symbols internally; only tracked source declarations and their compiler references are exported. CompilerIndex indicates build-dependent coverage, not complete semantic analysis. No LSP requests are needed for this engine. Windows remains on existing Tree-sitter/LSP. An explicitly selected existing store that fails to read reports an error instead of silently replacing compiler data.


## WinForms designer mining (4.12.1)

In addition to separate Designer files, Xanylizer finds parameterless
instance `void InitializeComponent()` methods in ordinary C# files when
Roslyn resolves a WinForms Control base class. Resources for inline forms
are checked next to the source file as `FormName.resx`. Deepfull reports
`designer_count` and prints index freshness reasons. Commit source changes
before running deepfull to produce a clean snapshot.

    dotnet run --project ./Xanylizer.csproj -- Star.csproj designer

Writes analysis-out/designer/index.json with static InitializeComponent operations,
source locations, partial declarations, base types, resource presence, coarse
structural groups and observed property frequencies. Groups are candidates, not validated templates. Property frequencies are global, not
control-type conditional. Unsupported statements are recorded. Invocation arguments
preserve Controls.Add/AddRange and lifecycle calls for subsequent hierarchy extraction.
No code generation or Designer round-trip validation is performed. Compilation errors
remain visible; a diagnostic-bearing report is not a verified semantic snapshot.


### Find suspected Vietnamese encoding errors

```powershell
xanylizer query strings --encoding-errors --limit 0
```

This scans current Git-tracked and nonignored untracked text sources, including C#, Designer, RESX and SQL; no semantic index or build is required. Use the existing --limit and --offset flags for pagination (0 returns all), and --root to select a repository. Each result includes the file, line, column, original fragment and a nullable suggested correction. It detects Windows-1258 text misread as Windows-1252 and common UTF-8 mojibake, with manual-review flags for suspicious fragments that cannot be decoded safely. It is heuristic, not an exhaustive VNI/TCVN3 converter; never apply suggestions blindly. Undecodable files are reported in warnings. The command is read-only.


## C/C++ (4.8.0)

Install the Python compiler bindings: `python -m pip install libclang`.
For PlatformIO projects run `xanylizer index` from the project root. This invokes
`pio run -t compiledb`; set `XANYLIZER_PIO_ENV` to select a board environment.
For an existing compilation database use `xanylizer index compile_commands.json`.
The database must be in the project root. Run the existing query commands afterwards.
The index contains compiler-resolved declarations and references for parsed translation units.
Cross-compiler-only flags and missing SDK headers may produce diagnostics and incomplete results;
this backend does not claim full coverage or silently fall back to syntax matching.

### C/C++ 4.9.0
Uses a process pool with fixed ordered batches and deterministic ID remapping. Set XANYLIZER_WORKERS (default up to 8, 1 for serial). Progress and timing are printed to stderr; stdout remains JSON. Diagnostics mark the index PartialCompilerIndex. Cross-compiler toolchain normalization is not yet implemented; do not use incomplete indexes to prove symbols unused. Run python -m unittest test_analyze_cpp from . to validate serial/parallel equivalence. Worker RAM requirements depend on TU size; lower the worker count if needed.

### C/C++ 4.9.1
Recognizes Xtensa, RISC-V and ARM embedded GCC drivers; probes their system include search list per compiler/language/options, disables host default includes, and drops a small allowlist of unsupported GCC code-generation flags. A failed probe skips the TU with diagnostics rather than using host headers. Target support depends on the installed LibClang; GCC built-in macros and target-specific headers may still differ. Validate against the actual firmware build; never treat an index as proof of unused code. PartialCompilerIndex is reported explicitly by status.

### C/C++ 4.9.2
Probes target support before analysis. For unsupported Xtensa only, attempts an explicit i386-none-elf approximation with GCC includes and Xtensa marker macros; diagnostics force PartialCompilerIndex. This is not ABI-equivalent to Xtensa and must not be used to prove dead code. Other unsupported targets fail explicitly. A native Xtensa-capable LibClang remains necessary for target-accurate analysis.

### C/C++ 4.9.3
Native Xtensa only: set XANYLIZER_LIBCLANG to the tested Espressif libclang DLL, or install it under ESP_CLANG_LIBS_PATH, ~/.xanylizer/esp-clang or ~/.espressif/tools/esp-clang-libs. The selected library is loaded in the parent and each spawned worker. The original Xtensa GCC target triple is retained. Unsupported targets fail before the worker pool starts; the i386 approximation is removed. An explicit library overrides auto-discovery for all targets. Python binding compatibility and full-project compiler diagnostics must still be verified.

### C/C++ 4.9.4
Assembly translation units (including explicit -x assembler-with-cpp) are excluded from the C/C++ AST and reported as uncovered, not silently ignored. Missing Arduino-generated .ino.cpp inputs can be parsed from the original .ino with a forced Arduino.h include; this does not reproduce Arduino-generated prototypes and remains partial. Existing generated files are parsed directly. Diagnostics identify their translation unit; target identity participates in the fingerprint. No changes to firmware source or build settings.

### C/C++ 4.9.5
Queries GCC predefined object-like macros with -dM in the cached include probe. Target integer type evidence is included in the fingerprint and in diagnostics for failing TUs. Compiler identity and intrinsic type macros are deliberately not overwritten: changing macros cannot guarantee ABI/type-system equivalence. Use the evidence to diagnose overload differences without changing project source. This version does not claim to resolve the WLEDMM min overload yet.

### C/C++ 4.9.6
Includes nested Clang diagnostic notes (including overload candidates) and probes actual canonical stdint/stddef typedefs for failing cross-compiler TUs. Does not alter compiler ABI or suppress overload errors. Assembly coverage remains explicitly excluded pending a separate implementation.

### C/C++ 4.9.7
For the observed ESP32-S3 GCC fast16 type mismatch, narrowly forwards GCC fast16 type/limit macros, preserving the native Xtensa target. Checks canonical header typedefs and reports compatibility mode as partial coverage. No firmware edits. This does not establish ABI equivalence or validate all compiler builtins.

### C/C++ 4.9.8
Preprocesses assembly with the compilation database's original compiler and flags (plain assembly is read directly), collects named labels, exports and simple direct calls as explicitly syntax-only diagnostic evidence. Does not inject inferred references into the semantic graph. Assembly remains partial coverage. Collapses repeated fast16 compatibility notices into one counted notice; verification failures and compiler diagnostics remain intact.

### Index exit status (4.9.9)
A successfully published index exits 0, including partial indexes with compiler errors or coverage diagnostics. A failed backend, failed publication, or source change during indexing still exits nonzero. This applies consistently to Roslyn, C/C++ and iOS. Inspect the manifest AnalysisLevel, CompilerErrors and WorkspaceDiagnostics (or query status/diagnostics) separately; exit 0 does not certify complete semantic coverage. Existing scripts that treated any diagnostics as an exit failure must explicitly check index quality.

### C/C++ 4.9.10
Assembly evidence follows GCC preprocessor line markers and excludes included dependency files from the primary TU's labels, exports and calls. The complete preprocessed text remains fingerprinted. Evidence is still syntax-only and is not injected into compiler-resolved references.

### C# 4.9.11

C# semantic indexing now analyzes independent Roslyn syntax trees concurrently in bounded batches and merges results in original tree order. Set `XANYLIZER_WORKERS` to a positive integer (default up to 8 logical processors, 1 for serial). Progress and elapsed syntax analysis/merge time are printed to stderr. The index schema and shared ID assignment remain unchanged. Verify serial/parallel index equivalence and performance on the target project before relying on the new release.

### C/C++ 4.10.0 experimental incremental cache
Opt in with XANYLIZER_CPP_CACHE=1. Reuses deterministic four-TU batches, not individual TUs. Cache is local under .git/xanylizer-cache/cpp and requires an explicit or discovered native LibClang. Keys include analyzer, bindings, library, command, compiler and environment identity; resolved include contents are validated. Errors are not cached. A full index is the default. Newly created/shadowing headers, changes in include lookup topology, compiler auxiliary files and other untracked inputs can invalidate this model: disable cache for those changes and before authoritative analysis. Cache mode remains partial and emits a warning. Cache files are JSON, not pickle. No cache data is committed.

### C/C++ 4.10.1
Fixes batch cache path dictionary being overwritten by merged source file paths. Separates cache_paths, batch_files and batch_id. Adds multi-batch cold/warm regression coverage.

### C/C++ 4.10.2
Experimental per-TU caching: set both XANYLIZER_CPP_CACHE=1 and XANYLIZER_CPP_CACHE_TU=1. Existing four-TU mode remains the default granularity. Logs distinguish cached and freshly parsed TUs. Includes a regression for changing one independent source file. Existing dependency shadowing limitations still apply; full indexing remains the authoritative default.

### C/C++ 4.10.3
Experimental cache keys now include normalized flags and recursive directory-name topology for source and explicit include roots, including normalized GCC system includes. Existing dependency hashes still validate content. Response files, modules, PCH, alternate sysroots and VFS overlays bypass cache. Compatibility verification failures are not cached. Implicit include paths, symlink target trees, untracked auxiliary files and concurrent changes remain limitations. Directory topology changes may conservatively invalidate multiple TUs.

### C/C++ 4.10.4
Reports wall-clock phase timings on stderr: setup, assembly, namespace, cache key, cache read/validation, cache write, worker wait, merge, finalize, backend total and serialization/stdout. Worker wait overlaps worker CPU activity; phase timings do not include all orchestration overhead. Index format and cache validation rules are unchanged; backend fingerprint change invalidates previous cache.

### C/C++ 4.10.5
Cache payloads now use gzip level 1 and compact JSON. Set XANYLIZER_CPP_CACHE_DIR to an absolute directory on a larger disk; per-project subdirectories isolate repositories. Cache writes are skipped below 128 MiB free on the cache volume and temporary files are cleaned on failure. This reserve is not a guarantee of enough space for index publication, especially when output and cache reside on different drives. Old cache files are not automatically removed; they are disposable and may be removed when no indexing process is running. Cache validation remains experimental.

### C/C++ 4.10.6
Prunes inactive cache keys and abandoned temporary files in the current project cache directory when all selected batch keys are known. Only recognized cache filenames older than one hour are eligible; active and recent files are preserved. Other project directories are not touched. Concurrent indexers using different configurations can still cause cache misses; no cross-process locking is implemented. Uses one compact JSON encoding before gzip write instead of streaming many tiny fragments, trading temporary memory for reduced serialization overhead.

### C/C++ 4.10.7
Accumulates merged declaration and source-span coordinates as sets, sorting only once per symbol. First occurrence metadata and base/interface order are retained. Coordinate order is canonical even for symbols observed in only one batch. Merge profiling includes final coordinate sorting. Added a regression test for remapped IDs, deduplication, sorting and metadata preservation.

### C/C++ 4.10.8
Memoizes include path and compiler executable resolution within a single index run; clears both caches before each run. Reuses stat-keyed libclang content digest at finalization and treats truncated gzip cache entries as misses. Dependency content validation and topology checks remain enabled. Added a regression test for repeated include path resolution.

### C# 4.10.9
Legacy .NET Framework projects on Windows prefer Visual Studio MSBuild discovered via vswhere, while SDK-style projects retain dotnet msbuild. Set XANYLIZER_MSBUILD to an explicit MSBuild executable path to override discovery. The loader requests ReferencePath alongside CscCommandLineArgs and supplements missing compiler metadata references using only resolved MSBuild paths, retaining aliases and embed-interop metadata. Backend and reference counts are logged to stderr. Restore target dependencies first; verify compiler diagnostics on the actual project. No index schema changes.

### C/C++ 4.10.10
Separates successful cache read phase timings into gzip read/decompression, JSON decode and dependency validation. Failed reads can contribute unclassified time. No dependency verification is removed.

### C# 4.10.11
Fixes full-framework MSBuild MSB1025 when its JSON formatter attempts to resolve compiler switches such as /nowarn:1701,1702,2008 as file paths. Compiler arguments are exported using a temporary MSBuild target and WriteLinesToFile; only ReferencePath uses JSON item output. Temporary files are removed after evaluation. Existing reference resolution and parallel indexing remain enabled. Windows integration requires verification.

### C/C++ 4.10.12
Optional orjson accelerates internal gzip JSON cache encoding and decoding when installed (`python -m pip install orjson`). Standard-library JSON remains available without additional dependencies and is used as a fallback on unsupported values. Cache format, dependency validation, and public V2 index schema are unchanged. Logs identify the active cache JSON codec. Added codec interoperability test.

### C/C++ 4.10.13
Opt-in whole merged result cache (`XANYLIZER_CPP_CACHE_WHOLE=1` with CPP_CACHE enabled). Key includes all ordered batch keys, backend namespace and current assembly evidence. On hit validates the union of observed dependency content hashes, bypasses per-batch reads and merge, and returns the same public index structure. Falls back to per-batch cache on miss. Whole writes require successful parsing of every TU and consistent dependency hashes, and skip verification failures. Existing experimental cache limitations remain; no change to .NET index publication. Cleanup keeps the active whole key as well as TU keys.

### C# 4.10.14
Reports wall-clock phase timings on stderr for source state, project loading, compilation creation, compiler diagnostics, declarations, parallel analysis, ordered merge, symbol metadata, compilation fingerprint and index export, plus total elapsed time. Roslyn may defer compilation work until diagnostics or semantic analysis; phase timings describe observed elapsed time, not exclusive CPU usage. The index schema is unchanged. Compare 1-worker and multi-worker runs on identical source and restored dependencies by checking the manifest and all shard SHA256 hashes. A warm filesystem cache may affect timings; repeat in alternating order before drawing performance conclusions.

### C# benchmark
Run `& ././benchmark-csharp.ps1 -Project Star.csproj -Workers 10` from the repository root with the current tool installed. The script indexes the same project twice, compares manifest and actual shard SHA256 hashes, records diagnostics and stderr phase timing in analysis-out/benchmark-csharp.json, and fails on mismatches or dirty source. It does not commit or push. Run repeatedly in alternating order manually for rigorous performance conclusions; this initial serial-first comparison may favor the second run due to warm caches.

### Whole cache integration regression
The C++ test suite now exercises cold/warm whole cache, single CPP edits, shared header edits and per-TU compiler flag changes, comparing semantic content against a cache-disabled run with the same batch partition. The test uses a synthetic compiler identity and namespace to isolate it from installed cross-toolchains, while exercising real batch keys and LibClang AST parsing.

### C# 4.10.15
Replaces worker-sized batch barriers with a bounded rolling window of up to four trees per worker and a semaphore limiting active semantic analysis to the configured worker count. Merges results in original syntax-tree order while other workers continue analysis. Serial mode avoids task scheduling. The analysis timing now measures elapsed scheduling/ordered-wait time (parallel work can overlap merge); merge remains elapsed merge time. Validate shard/manifest equivalence and benchmark on the target project. A slow early tree can still temporarily fill the bounded window; memory use is traded against scheduling utilization.

### C# 4.10.16
Fixes CS0136 in the rolling analysis pipeline by separating the export result variable from per-tree results; removes the unused Git helper. No scheduling or index format changes.

### C# 4.10.18
Experimental opt-in whole index reuse: set XANYLIZER_CSHARP_CACHE=1. MSBuild evaluation and Roslyn compilation creation still run. A cache hit skips compiler diagnostics, semantic analysis and export only when the clean source fingerprint, ordered compiler arguments, file-backed syntax snapshots, assembly contents and reference metadata, analyzer/Roslyn module identities and runtime identity match, and the existing manifest and all shard hashes validate. Response files bypass reuse. Cache records are written only after a diagnostic-free full index. The cache record is analysis-out/cache-csharp.json; delete it or unset the variable to force full analysis. This is not a persistent Roslyn compilation cache or per-file incremental analysis. Concurrent source/dependency changes and custom compiler inputs require full indexing; experimental validation is still required. Normal indexing and serial/parallel benchmark should run with the variable unset.

### C# cache invalidation regression
Run `& ././test-csharp-cache.ps1` with the installed tool. Builds an isolated temporary .NET 9 Git fixture, compares cache-enabled results with independent cache-disabled full indexes, exercises clean/dirty source, cross-file signature changes, ignored DLL changes, compiler flags, missing/corrupt shards, corrupt manifest and index-only commits. Writes analysis-out/benchmark-csharp-invalidation.json even on failure. Does not modify production source or push. Requires .NET 9 SDK and Git. Cache stays opt-in pending regression results.

### C# 4.10.19
Whole index reuse is enabled by default after all 14 fixture invalidation cases and the STAR cold/warm benchmark passed. Set XANYLIZER_CSHARP_CACHE=0 for a forced full index. The cache record is now local to the Git directory (`git rev-parse --git-path xanylizer-cache/csharp/manifest.json`), not a publishable index file. The first run after upgrading is cold. Serial/parallel benchmark explicitly disables cache and restores the previous environment. Dirty sources, unsupported inputs and invalid records fall back to full indexing. No per-file incremental compilation is implemented. The earlier 4.10.18 opt-in instructions are historical.

### Unified cache layout (4.10.20)
Local generated caches use the Git metadata directory: `.git/xanylizer-cache/csharp/manifest.json` and `.git/xanylizer-cache/cpp/*.json.gz`. Git pointer files (linked worktrees and submodules) are resolved with git rev-parse. Existing XANYLIZER_CPP_CACHE_DIR override is unchanged. Old cache directories/files are not migrated or deleted; the first run uses a cold cache. No iOS cache directory is created until an iOS cache is implemented. Published analysis-out files are unchanged.

## Publish a project index

The publishing script lives in this repository and runs against the selected project.

```powershell
& R:\xanylizer\tools\Publish-Index.ps1 -Project R:\Star\Star.csproj -NoPush
```

The script commits changed index files. Omit `-NoPush` to also push that commit. Source changes must already be committed.
The former STAR-specific ForEach script is preserved in `tools/legacy/Invoke-StarForEach.ps1`.
It requires the old StarAnalyzer source and is not supported by the current CLI.

For opt-in exact external method/property FindUsage in Python, see [external member usage](EXTERNAL_MEMBER_USAGE.md). This separate index is bounded, not full compiler coverage.
