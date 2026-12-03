"""Проверяет рабочую функцию переходов фаз на граничных и аварийных сценариях."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from test_flap_timeout import function

ROOT = Path(__file__).resolve().parents[1]
PREFIX = r'''
#include <cstdint>
#include <cstdio>
enum class Phase : uint8_t { WarmUp=0, Plateau=1, Finish=2 };
uint8_t s_lastPhase=0;
struct { float supplySet_C[3]={22,24,18}; } g_defrostParams;
#define CHECK(x) do { if(!(x)) {std::printf("FAIL line %d: %s\n",__LINE__,#x);return 1;} } while(0)
'''
SUFFIX = r'''
int main() {
 // До обоих порогов продолжаем нагрев; равенство уже разрешает переход.
 CHECK(SelectPhase(-4.01f,-12,21.99f,true,true)==Phase::WarmUp);
 CHECK(SelectPhase(-4,-12,12,true,true)==Phase::Plateau);
 CHECK(SelectPhase(-8,-12,22,true,true)==Phase::Plateau);
 CHECK(SelectPhase(-8,-12,30,false,true)==Phase::WarmUp);
 // Уставка берётся из действующих параметров фазы нагрева, не из константы.
 g_defrostParams.supplySet_C[0]=18;
 CHECK(SelectPhase(-8,-12,18,true,true)==Phase::Plateau);
 // Подозрение на выпадение не разрешает переход по продукту; воздух независим.
 CHECK(SelectPhase(10,2,12,true,false)==Phase::WarmUp);
 CHECK(SelectPhase(10,2,18,true,false)==Phase::Plateau);
 // Финиш требует холодной точки, тёплой недостаточно.
 s_lastPhase=1;
 CHECK(SelectPhase(12,.99f,18,true,true)==Phase::Plateau);
 CHECK(SelectPhase(12,1,18,true,true)==Phase::Finish);
 CHECK(SelectPhase(12,2,18,true,false)==Phase::Plateau);
 // Понижение T и смена доступных щупов не откатывают достигнутую фазу.
 CHECK(SelectPhase(-8,-12,4,true,true)==Phase::Plateau);
 s_lastPhase=2;
 CHECK(SelectPhase(-8,-12,4,true,true)==Phase::Finish);
 CHECK(SelectPhase(-8,-12,4,false,false)==Phase::Finish);
 // При одном рабочем щупе hot=cold; уже прогретый продукт сразу выбирает финиш.
 s_lastPhase=0;
 CHECK(SelectPhase(-4,-4,4,false,true)==Phase::Plateau);
 CHECK(SelectPhase(1,1,4,false,true)==Phase::Finish);
 // Последовательность с охлаждением после впрыска и новым запуском.
 s_lastPhase=static_cast<uint8_t>(SelectPhase(-4,-10,12,true,true));
 s_lastPhase=static_cast<uint8_t>(SelectPhase(-5,-11,10,true,true));
 CHECK(s_lastPhase==1);
 s_lastPhase=static_cast<uint8_t>(SelectPhase(8,1,20,true,true));
 CHECK(s_lastPhase==2);
 s_lastPhase=0;
 CHECK(SelectPhase(-10,-15,4,true,true)==Phase::WarmUp);
 std::puts("PASS: phase thresholds, air validity, fallout veto, single probe, forward-only transitions");
}
'''


def main():
    """Компилирует извлечённую функцию прошивки; физические выходы не используются."""
    source = (ROOT / 'STM32CubeIDE/ProjectCode/DefrostControl.cpp').read_text(encoding='utf-8')
    # Дополнительно проверяем подключение функции к реальным входам и сброс нового цикла.
    reset = function(source, 'static void ResetState()')
    assert 's_lastPhase = static_cast<uint8_t>(Phase::WarmUp)' in reset
    step = function(source, 'static void ControlStep1s()')
    assert 'SelectPhase(fishHot_C, fishCold_C, airIn.T_sup_avg_C,' in step
    assert 'airIn.okL != 0u || airIn.okR != 0u, falloutPending == 0u' in step
    air_step = function(source, 'static void ControlStep1s_AirOnly()')
    assert 'static_cast<uint8_t>(phase) < s_lastPhase' in air_step
    compiler = shutil.which('cl') or shutil.which('g++') or shutil.which('clang++')
    if not compiler:
        raise SystemExit('Нужен C++14-компилятор в PATH (для MSVC — Developer Command Prompt).')
    with tempfile.TemporaryDirectory(prefix='defrost_phases_') as folder:
        folder = Path(folder)
        cpp, exe = folder / 'test.cpp', folder / 'test.exe'
        cpp.write_text(PREFIX + function(source, 'static Phase SelectPhase(') + SUFFIX, encoding='utf-8')
        if Path(compiler).name.lower() == 'cl.exe':
            args = [compiler, '/nologo', '/EHsc', '/std:c++14', '/utf-8', str(cpp), '/Fe:' + str(exe)]
        else:
            args = [compiler, '-std=c++14', str(cpp), '-o', str(exe)]
        subprocess.run(args, cwd=folder, check=True)
        subprocess.run([str(exe)], check=True)


if __name__ == '__main__':
    main()
