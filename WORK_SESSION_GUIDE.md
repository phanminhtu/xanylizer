# Hướng dẫn làm việc với Xanylizer

Tài liệu này dành cho các phiên ChatGPT, Codex CLI và người sử dụng Xanylizer.
Bắt đầu bằng index, lấy ngữ cảnh vừa đủ, kiểm tra độ mới và theo dõi kết quả
kiểm thử. Các lệnh bên dưới chạy từ thư mục được nêu ở từng phần.

## 1. Xác định công việc

- Repo công cụ là [Xanylizer](https://github.com/phanminhtu/xanylizer).
- Tiến độ migration nằm ở [XANY-013](https://github.com/phanminhtu/Task/blob/main/Xanylizer/XANY-013.md)
  trên nhánh main của repo Task.
- Đọc AGENTS.md của repo đang làm việc. Khi sửa Xanylizer, đọc thêm phần liên quan
  trong PYTHON_MIGRATION.md.
- Kiểm tra branch, commit và thay đổi chưa lưu trước khi sửa. GitHub main là
  nguồn chuẩn. Giữ nguyên thay đổi ngoài phạm vi.

## 2. Cài đặt từ mã nguồn

Chạy tại thư mục gốc Xanylizer. Cần Git, Python 3.11+ và .NET SDK theo global.json.
Python cần các dependency tương ứng với chức năng sử dụng.

~~~powershell
dotnet --version
python --version
dotnet build Xanylizer.csproj
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
python -m pip install -r requirements-pattern.txt -r requirements-cpp.txt -r requirements-ios.txt
if ($LASTEXITCODE -ne 0) { throw 'Install failed' }
~~~

Có thể dùng trực tiếp python xanylizer.py hoặc xanylizer nếu đã cài .NET tool.
Các thao tác phân tích ngữ nghĩa bằng Roslyn và đánh giá MSBuild cần .NET.
Tra cứu index đã có bằng Python không cần .NET. Phân tích C/C++ và iOS có
dependency và yêu cầu nền tảng riêng.

## 3. Tra cứu một repo

Chạy trong thư mục gốc repo đích. Ví dụ sau dùng index chuẩn
analysis-out/index.json. Nếu index được tạo bằng index-all, chọn đường dẫn
analysis-out/projects/TEN.csproj/index.json tương ứng.

~~~powershell
xanylizer query status --path .\analysis-out\index.json
xanylizer query stats --path .\analysis-out\index.json
xanylizer query search IndexV2 --path .\analysis-out\index.json --limit 20
~~~

Thay IndexV2 bằng tên cần tìm. Sau khi có tên kiểu đầy đủ, dùng các lệnh
members, refs, calls, inheritance hoặc dependencies. Ví dụ tại repo Xanylizer:

~~~powershell
xanylizer query members IndexV2 --path .\analysis-out\index.json --detail
xanylizer query refs IndexV2 --path .\analysis-out\index.json --limit 20
xanylizer query dependencies IndexV2 --path .\analysis-out\index.json --direction out --depth 2 --limit 20
~~~

Dùng ID trả về từ kết quả để đọc đúng source bằng query source. query at nhận
tên kiểu, --file, --line và --column. Dòng và cột bắt đầu từ 1, cột tính theo
UTF-16. Giới hạn mặc định là 20. Dùng --offset để phân trang. --limit 0 lấy
toàn bộ, chỉ dùng khi cần.

Kiểm tra fresh, complete, diagnostics và loại reference. Index mới vẫn có thể
thiếu binding, reflection hoặc dependency ngoài repo. SyntaxInvocation là
ứng viên suy luận. Kết quả rỗng chưa đủ để kết luận không có lời gọi.

Nếu thiếu index, báo rõ cho người dùng. Khi đã được phép tạo index và có
toolchain, chạy lệnh dưới đây với đường dẫn project thực, rồi kiểm tra status.
Lệnh tạo index có thể tạo hoặc cập nhật AGENTS.md cạnh project.

~~~powershell
xanylizer index .\Xanylizer.csproj
xanylizer query status --path .\analysis-out\index.json
~~~

Ví dụ trên chạy tại repo Xanylizer. Với repo khác, chọn đúng .csproj.
Project cần restore và có thể cần build các project tham chiếu. Không tự ý
đọc hàng loạt source khi index thiếu thông tin.

## 4. Lấy context cho agent

Chạy tại repo đích có index. Xem giao thức trước khi tạo kế hoạch truy vấn.

~~~powershell
xanylizer capabilities
$plan = '{"status":"ready","normalized_request":"Inspect IndexV2","intent":"analyze","queries":[{"operation":"search","target":"IndexV2","match":"exact","include_source":true}],"rule_terms":[]}'
$plan | xanylizer context --path .\analysis-out\index.json --budget 4000 --limit 20
~~~

Thay tên symbol và đường dẫn index theo repo đích. Với yêu cầu sửa mã, đặt
intent là fix, modify hoặc rename và khai báo rule_terms phù hợp. Đọc AGENTS.md
riêng. Kiểm tra warnings, omitted, required_rules_omitted và truncated nếu có.
Context mặc định dùng ngân sách ước lượng 4.000 token. Truy vấn thêm phần thiếu
thay vì mở toàn bộ repo. Nếu index chưa đủ, báo giới hạn và xin quyền đọc thêm
khi chưa được phép.

## 5. Tạo index Python thử nghiệm

Chạy tại repo Xanylizer, nơi có xanylizer.py và Xanylizer.csproj.

~~~powershell
python xanylizer.py index Xanylizer.csproj --engine python --configuration Debug
python xanylizer.py query status --path .\analysis-out\python-syntax\index.json
~~~

Python dùng MSBuild để lấy Compile và DefineConstants. Có thể truyền
--framework cho project nhiều target. Dùng --replace để xây lại index Python
cũ đã được kiểm tra thuộc cùng project. Công cụ từ chối ghi đè dữ liệu lạ hoặc
shard bị thay đổi.

~~~powershell
dotnet msbuild Xanylizer.csproj -nologo -p:Configuration=Debug -getProperty:MSBuildProjectFullPath,TargetFramework,DefineConstants -getItem:Compile | Set-Content -Encoding utf8 msbuild.json
if ($LASTEXITCODE -ne 0) { throw 'MSBuild failed' }
python xanylizer.py index Xanylizer.csproj --engine python --evaluated msbuild.json --replace
~~~

Lệnh --replace cần index Python hợp lệ đã tồn tại. Bỏ cờ này khi tạo lần đầu.
Export phải thuộc đúng project và cấu hình. Index Python ghi vào
analysis-out/python-syntax, báo analysis_level Syntax và complete false.
Roslyn vẫn là mặc định. Index Python chưa thay thế toàn bộ ngữ nghĩa Roslyn.

Nếu đã có index Roslyn và Python của cùng project và Git tree, đối chiếu các
cạnh được Python phát hiện như sau.

~~~powershell
python tools/compare-csharp-syntax-index.py analysis-out/python-syntax/index.json analysis-out/index.json
~~~

Kết quả matched chỉ đo cạnh đã phát hiện. Kết quả rỗng không chứng minh
độ chính xác. Cần kiểm tra cả cạnh bị bỏ sót và dự án thực.

Cache model khai báo theo file (tùy chọn, không phải semantic incremental):

~~~powershell
python xanylizer.py index Xanylizer.csproj --engine python --replace --model-cache analysis-out/file-models.sqlite
~~~

Kiểm tra hits/misses trong manifest. File không đổi được dùng lại declaration
model; file thay đổi hoặc projection thay đổi chỉ làm mất hiệu lực model
tương ứng. Binding vẫn chạy toàn project. STAR đo cache warm 36,73s so với
cold 40,21s, 283 file dùng lại và exact shard parity. Vẫn là tùy chọn.

Nếu cần tìm ứng viên chưa bind bằng Python mà không dùng Roslyn, tạo sidecar
SQLite từ index Python mới, còn fresh và có DefineConstants:

~~~powershell
python xanylizer.py candidate-build analysis-out/python-syntax/index.json --output analysis-out/candidates.sqlite
python xanylizer.py candidate-query analysis-out/candidates.sqlite --name NotNull --binding-status unbound_candidate --operation Invocation --limit 10
python xanylizer.py candidate-query analysis-out/candidates.sqlite --identifier '^Name$' --statement foreach_statement --type-mode implicit
~~~

Sau khi index Python đã cập nhật, dùng DB cũ làm cache chỉ đọc:

~~~powershell
python xanylizer.py candidate-build analysis-out/python-syntax/index.json --output analysis-out/candidates-new.sqlite --previous analysis-out/candidates.sqlite
~~~

Giữ cả hai file đến khi xác minh DB mới. `file_model_reuse` cho biết file hit/miss.
Chỉ dùng lại dữ liệu file khi hash source, target đã bind, danh mục tên, define
và phiên bản parser/tool đều khớp; đổi kiểu/khai báo khiến target ở file không
đổi khác đi thì file đó vẫn được parse lại. Đây là incremental candidate model,
không phải incremental semantic binding. DB cũ chưa có fingerprint sẽ tự
build lại đầy đủ. DB mới nên nằm trong analysis-out hoặc ngoài repo.

File SQLite là snapshot tùy chọn, không ghi đè index và không đọc lại source
khi query. unbound_candidate chỉ là ứng viên cú pháp; có thể là method ngoài
repo hoặc local/dynamic, không khẳng định thiếu reference Roslyn. Tra cứu
member đã bind bằng findusage với symbol ID trước; dùng candidate-query như
fallback, rồi xác minh binding bằng nhóm fixture/đối chiếu nếu cần.

## 6. Sửa mã và kiểm thử

Ưu tiên xem trước. Các lệnh named-preview và safe-cast-preview chỉ cung cấp
bản xem trước. Phép sửa dùng Roslyn có kiểm tra binding và hash được mô tả
trong README.md. Không áp dụng sửa tự động từ ứng viên syntax chưa xác minh.

~~~powershell
python xanylizer.py named-preview Xanylizer.csproj --evaluated msbuild.json --file Program.cs --diff
python xanylizer.py safe-cast-preview --help
python xanylizer.py designer-move-python --help
~~~

Lệnh named-preview có thể trả danh sách rỗng. Với designer-move-python cần
index Roslyn hợp lệ và .NET để xác minh. Đọc điều kiện của lệnh trước khi apply.

~~~powershell
python -m unittest discover -p "test_*.py"
if ($LASTEXITCODE -ne 0) { throw 'Tests failed' }
dotnet build Xanylizer.csproj
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
~~~

CI Verify chạy Windows và Ubuntu, gồm kiểm thử tích hợp Roslyn, đóng gói và
self-check. Test Python cục bộ có thể bỏ qua test cần .NET. Khi thiếu SDK,
theo dõi CI của đúng commit và đọc log nếu thất bại.

### Làm việc theo nhóm trường hợp

Áp dụng cho mọi loại công việc có nhiều trường hợp tương tự nhau.

1. Xác định phạm vi và liệt kê các loại cần xử lý từ index, báo cáo hoặc
   dữ liệu đã có. Ghi rõ phần chưa biết. Không quét toàn repo nếu chưa cần.
2. Gom các trường hợp dùng chung quy tắc xử lý. Mỗi nhóm ghi phạm vi,
   ví dụ đại diện và điều kiện đạt.
3. Tách một ví dụ nhỏ của từng nhóm. Chạy thử, sửa quy tắc và đối chiếu
   kết quả mong đợi. Nếu xuất hiện khác biệt có ý nghĩa, tách nhóm hoặc
   thêm ví dụ cho nhánh đó.
4. Áp dụng quy tắc đã kiểm chứng cho mọi thành viên trong phạm vi.
   Dùng index hoặc danh sách đã có để theo dõi các trường hợp còn thiếu.
5. Xác minh độ phủ từng nhóm và các trường hợp chưa phân loại. Chỉ kết luận
   hoàn tất toàn bộ khi mọi trường hợp trong phạm vi đã được xử lý và kiểm
   chứng. Ví dụ đạt cho thấy quy tắc hoạt động với ví dụ đó.

Với binding, xem tests/binding/README.md để chọn ca nhỏ. Chạy
`python tools/test-binding-cases.py overload` để kiểm tra riêng một loại.
Đối chiếu Roslyn từng ca qua workflow Binding cases khi cần. Index toàn project
chỉ chạy theo yêu cầu qua Verify với full_index.

## 7. Tiếp tục migration ở phiên khác

1. Đọc AGENTS.md, task XANY-013 và mục liên quan trong PYTHON_MIGRATION.md.
2. Kiểm tra commit main và CI mới nhất. Không coi báo cáo cũ là bằng chứng mới.
3. Dùng index để xác định phần cần sửa. Chỉ đọc source có mục tiêu khi đã
   được phép. Nêu rõ nếu thiếu quyền hoặc dữ liệu.
4. Phân loại trường hợp theo nhóm chức năng, kiểm chứng ví dụ nhỏ rồi áp dụng
   cho các thành viên trong nhóm. So sánh với Roslyn trên cùng nguồn, cấu hình
   và reference. Ghi nhận matched, mismatched, unverified và phần chưa được đo.
5. Chạy test, sửa lỗi, commit các thay đổi được phép và kiểm tra CI.
6. Cập nhật XANY-013 trên Task main sau khi xác minh. Ghi rõ phần còn thiếu.
7. Giữ Roslyn cho các trường hợp chưa xác minh. Chỉ bỏ Roslyn khi có phê duyệt.

Ưu tiên tiếp theo gồm binding, overload, kế thừa, reference liên kiểu,
kiểm chứng phép sửa và benchmark trên Star/BMS/CreateModel. Đọc roadmap và
task hiện tại để xác định thứ tự thực tế.

## 8. Prompt bàn giao

Sao chép đoạn sau vào phiên mới và bổ sung yêu cầu cụ thể nếu có.

~~~text
Tiếp tục migration Xanylizer tại https://github.com/phanminhtu/xanylizer.
Đọc AGENTS.md, WORK_SESSION_GUIDE.md và PYTHON_MIGRATION.md.
Đọc Xanylizer/XANY-013.md trên main của repo phanminhtu/Task.
Kiểm tra GitHub main và CI mới nhất trước khi làm.
Ưu tiên index, báo khi thiếu ngữ cảnh và xin quyền trước khi đọc hàng loạt source.
Triển khai nhóm chức năng còn thiếu, kiểm thử với Roslyn, sửa lỗi và commit
các thay đổi trong phạm vi đã được phê duyệt lên main.
Theo dõi CI Windows/Ubuntu, cập nhật task sau khi xác minh.
Giữ Roslyn mặc định cho đến khi đủ bằng chứng và có phê duyệt thay đổi.
Báo ngắn gọn kết quả, CI, phần còn thiếu và blocker thực sự.
~~~

## 9. Khi gặp lỗi

- Index stale hoặc thiếu shard cần kiểm tra trạng thái và nguồn trước khi dùng.
  Xây lại khi được phép và có toolchain phù hợp.
- Không tìm thấy symbol cần kiểm tra tên đầy đủ, đúng project, đúng index và
  giới hạn coverage. Có thể dùng search hoặc context có giới hạn.
- MSBuild thất bại cần kiểm tra SDK, restore, framework và cấu hình.
- CI thất bại cần đọc log đúng job, tái hiện phần có thể chạy, sửa và xác minh
  lại. Không đánh dấu hoàn thành khi chưa đạt.
