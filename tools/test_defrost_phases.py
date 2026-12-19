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
#include "ColdProbeFallback.hpp"
#include "ButtonEvents.hpp"
enum class Phase : uint8_t { WarmUp=0, Plateau=1, Finish=2 };
uint8_t s_lastPhase=0;
struct {
 float supplySet_C[3]={22,24,18};
 uint16_t airOnlyPhaseWarmUp_min=60, airOnlyPhasePlateau_min=360, maxRuntime_min=480;
 float fishColdTarget_C=7;
 uint8_t debugDisableTargetTStop=0;
} g_defrostParams;
namespace Model { uint16_t Device_AlarmFlags=0, Sensor_AlarmFlags=0; }
ButtonEventQueue g_buttonEvents;
uint32_t TimeFromStart=123;
void osKernelLock() {}
void osKernelUnlock() {}
constexpr uint8_t kSensFish1_T=3, kSensFish2_T=4;
uint8_t usable=3;
float measured[2]={}, heatScale=0;
bool pending=false, stopped=false;
struct {
 ColdProbeFallback coldProbe;
 uint8_t prevFishEnableMask=0, productFallen[2]={}, airOnlyActive=0;
 uint8_t airOnlyFromProduct=0, airOnlySwitchPhase=0;
 uint16_t fishMaskStable_s=0, rateExceedCount=0;
 uint32_t runtimeSeconds=0, airOnlyRemain_s=0, airOnlySwitchRuntime_s=0;
} g;
namespace Sensor {
uint8_t IsProductFalloutPending(uint8_t index) { return pending && index==4; }
}
struct { uint8_t Active=1; } Sensor_array[5];
float FilteredSensorT_C(uint8_t index) { return measured[index-3]; }
uint8_t HandleSensorAlarmsForControl() { return usable; }
void DefrostControl_SetEnabled(uint8_t enabled) { stopped = enabled == 0; }
float Clamp(float x, float lo, float hi) { return x < lo ? lo : (x > hi ? hi : x); }
struct { float T_sup_avg_C=24; uint8_t okL=1, okR=1; } airIn;
struct Limits { float fishHotMax_C; };
Limits GetLimits(Phase) { return {18}; }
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
 // Данные журнала 02:23:46 → 02:23:56. Тёплый щуп уже выше цели.
 s_lastPhase=1;
 // Журнал начался после запуска; для проверки используем расписание от начала работы.
 g.runtimeSeconds=4*3600+27*60+40;
 measured[0]=9.925f; measured[1]=-2.184f;
 SimulateControlDecision();
 CHECK(!stopped && !g.airOnlyActive && s_lastPhase==1);
 pending=true; measured[1]=12;
 SimulateControlDecision();
 CHECK(!stopped && s_lastPhase==1 && g.coldProbe.coldMask==2);
 pending=false; usable=1; g.productFallen[1]=1; measured[0]=9.934f;
 SimulateControlDecision();
 CHECK(!stopped && g.airOnlyActive && s_lastPhase==1 && heatScale==1);
 measured[0]=17.7f;
 SimulateControlDecision();
 CHECK(heatScale>0.49f && heatScale<0.51f);
 measured[0]=18;
 SimulateControlDecision();
 CHECK(heatScale==0);
 g.runtimeSeconds=360*60;
 usable=3; g.productFallen[1]=0; measured[1]=2;
 SimulateControlDecision();
 CHECK(!stopped && g.airOnlyActive && s_lastPhase==2 && heatScale==0);
 g.runtimeSeconds=480*60;
 SimulateControlDecision();
 CHECK(stopped && g.airOnlyRemain_s==0);
 // При выпадении горячего щупа холодный остаётся в продуктовом контуре.
 g={}; stopped=false; s_lastPhase=1; usable=3; measured[0]=2; measured[1]=10;
 SimulateControlDecision();
 usable=1; g.productFallen[1]=1;
 SimulateControlDecision();
 CHECK(!g.airOnlyActive && !stopped);
 measured[0]=7;
 SimulateControlDecision();
 CHECK(stopped);
 // Старый GET_EVENT пропускает аварии и подтверждает кнопки в том же порядке.
 ButtonEventQueue& queue=g_buttonEvents;
 uint8_t session[16]={}, wire[61]={};
 Model::Device_AlarmFlags=1;
 QueueAlarmChanges();
 QueueAlarmChanges(); // Не дублируем неизменное состояние.
 queue.Push(2,124);
 CHECK(queue.ReadEvent(session,wire,true)==34 && wire[33]==2 && wire[24]==1);
 CHECK(queue.AckEvent(session,2));
 CHECK(queue.ReadEvent(session,wire,true,true)==61 && wire[33]==6 && wire[52]==1);
 CHECK(queue.ReadEvent(session,wire,true,true)==61 && wire[33]==6);
 CHECK(queue.AckEvent(session,1) && !queue.Pending());
 // В одном такте сброс устройства и появление новой аварии датчика.
 Model::Device_AlarmFlags=0; Model::Sensor_AlarmFlags=1u<<9;
 QueueAlarmChanges();
 CHECK(queue.ReadEvent(session,wire,true,true)==61 && wire[52]==0 &&
       wire[54]==1 && wire[57]==2 && wire[58]==0);
 CHECK(queue.AckEvent(session,3));
 Model::Sensor_AlarmFlags=0;
 QueueAlarmChanges();
 CHECK(queue.ReadEvent(session,wire,true,true)==61 && wire[59]==2);
 CHECK(queue.AckEvent(session,4) && !queue.Pending());
 std::puts("PASS: cold fallout, timed finish/stop, heat protection, hot fallout, alarm event compatibility");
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
    assert 'airIn.okL != 0u || airIn.okR != 0u, !falloutPending' in step
    schedule = source[source.index('     static uint32_t AirOnlyMinToSec('):
                      source.index('     static void StepExhaustByHumidityError(')]
    # Исполняем секцию принятия решения из рабочего шага, заменяя периферию и ПИД заглушками.
    decision = step[step.index('         const float fish1_C'):
                    step.index('         // Ограничение по скорости прогрева')]
    simulation = ('void SimulateControlDecision() {\n' +
                  decision.replace('         const Targets tgt = GetTargets(phase);', '') +
                  '\nheatScale=heatScale01; s_lastPhase=static_cast<uint8_t>(phase);'
                  '\n}\n')
    # В расчёте до защиты нужны только продуктовые температуры и фазовые лимиты.
    start = simulation.index('         // Переводим уставку влажности')
    end = simulation.index('         float heatScale01', start)
    simulation = simulation[:start] + simulation[end:]
    compiler = shutil.which('cl') or shutil.which('g++') or shutil.which('clang++')
    if not compiler:
        raise SystemExit('Нужен C++14-компилятор в PATH (для MSVC — Developer Command Prompt).')
    with tempfile.TemporaryDirectory(prefix='defrost_phases_') as folder:
        folder = Path(folder)
        cpp, exe = folder / 'test.cpp', folder / 'test.exe'
        cpp.write_text(PREFIX + function(source, 'static Phase SelectPhase(') + schedule + simulation + function(source, 'static void QueueAlarmChanges()') + SUFFIX, encoding='utf-8')
        if Path(compiler).name.lower() == 'cl.exe':
            args = [compiler, '/nologo', '/EHsc', '/std:c++14', '/utf-8', str(cpp), '/Fe:' + str(exe)]
        else:
            args = [compiler, '-std=c++14', str(cpp), '-o', str(exe)]
        include = ROOT / 'STM32CubeIDE/ProjectCode'
        args.extend([('/I' if Path(compiler).name.lower() == 'cl.exe' else '-I') + str(include)])
        subprocess.run(args, cwd=folder, check=True)
        subprocess.run([str(exe)], check=True)


if __name__ == '__main__':
    main()
