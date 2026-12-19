"""Посекундная проверка распознавания выпадения и решений контроллера без подключения к установке."""
import sys
import shutil
import subprocess
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
from test_defrost_phases import PREFIX, ROOT, function

SRC = ROOT / 'STM32CubeIDE/ProjectCode'

# Периферия заменена входным потоком. Пределы соответствуют журналу 18–19 декабря.
ADAPTER = r'''
constexpr int SQ=7;
constexpr int kSensSupLeft_T_H=0,kSensSupRight_T_H=1,kSensReturn_T_H=2;
constexpr float kDt_s=1, kSupplyTInferOffsetFromReturn_C=2;
namespace Model {
constexpr uint16_t kDeviceAlarmProductTUpLeft=8192,kDeviceAlarmProductTUpRight=16384;
constexpr uint16_t kSensorAlarmProductTDownLeft=256,kSensorAlarmProductTDownRight=512;
}
struct Channel {int Active=1,UseInDefrost=1,TypeOfSensor=1;} Sensor_array[SQ];
int raw[SQ], T_Clamped[TQ][SQ];
int8_t T_ClampHit[TQ][SQ];
float T_Average[TQ][SQ];
namespace Sensor {
int8_t GetProductThermalChaseDir(unsigned char);
// Чтение последнего пакета и кольцевого буфера вместо обмена по шине.
int GetData(unsigned,int i,int){return raw[i];}
float GetAverageT_Deci(unsigned t,int i){return T_Average[t%TQ][i];}
}
bool DefrostControl_IsEnabled(){return !stopped;}
void DefrostControl_SetEnabled(uint8_t on){stopped=!on;}
float Clamp(float x,float a,float b){return x<a?a:(x>b?b:x);}
struct Limits {float fishHotMax_C,fishHotRateMax_Cps,fishDeltaMax_C,supplyMax_C;};
struct Targets {float supplySet_C,returnTargetRH_percent;};
struct {float mL,mR,mRet,T_sup_avg_C; int okL=1,okR=1,okRet=1;} airIn;
'''
DRIVER = r'''
// Каждый процесс соответствует отдельному пуску. Выводим только смену состояния и контрольные точки.
int main(){
 Sensor_array[3].TypeOfSensor=Sensor_array[4].TypeOfSensor=2;
 int prior=-1,mask;
 TimeFromStart=0;
 while(scanf("%d%d%d%d%d%d",raw,raw+1,raw+2,raw+3,raw+4,&mask)==6){
  ++TimeFromStart;
  for(int i=0;i<5;++i){
   if(i>=3) Sensor_array[i].Active=(mask>>(i-3))&1;
   if(!Sensor_array[i].Active) continue;
   Sensor::ApplyTemperatureClampedBufferAndAverage(i,TimeFromStart);
  }
  DetectSensorAlarms1s();
  airIn.mL=FilteredSensorT_C(0); airIn.mR=FilteredSensorT_C(1);
  airIn.mRet=FilteredSensorT_C(2); airIn.T_sup_avg_C=(airIn.mL+airIn.mR)/2;
  decide();
  int alarm=Model::Device_AlarmFlags>>13;
  int state=s_lastPhase+4*g.airOnlyActive+8*g.prevFishEnableMask+32*alarm+128*g.coldProbe.active;
  if(state!=prior || stopped || g.runtimeSeconds==17160 || g.runtimeSeconds==17760 || g.runtimeSeconds==16260 || g.runtimeSeconds==24231 || g.runtimeSeconds==28800 || g.runtimeSeconds==33000)
   printf("%u %d %d %d %d %d %.4f %.4f %.4f %d\n",g.runtimeSeconds,s_lastPhase,
    g.airOnlyActive,g.prevFishEnableMask,alarm,g.coldProbe.active,FilteredSensorT_C(3),
    FilteredSensorT_C(4),stopped?0:heatScale,stopped);
  prior=state;
  if(stopped) break;
  ++g.runtimeSeconds;
 }
}
'''


def build():
    """Берём фильтры, классификатор и ветви регулирования из текущих исходников."""
    c = (SRC/'DefrostControl.cpp').read_text(encoding='utf8')
    d = (SRC/'Data.cpp').read_text(encoding='utf8')
    header = (SRC/'Data.hpp').read_text(encoding='utf8')
    tq = next(line for line in header.splitlines() if line.startswith('#define TQ '))
    pre = PREFIX[:PREFIX.index('namespace Sensor')].replace('22,24,18','22,24,20').replace(
        '} g_defrostParams;', '''
 float fishHotMax_C[3]={16,18,18},fishHotRateMax_Cps[3]={1.f/60,2.f/60,.6f/60};
 float fishDeltaMax_C[3]={20,24,15},supplyMax_C[3]={24,26,22},returnTargetRH_percent[3]={60,67,72};
} g_defrostParams;''').replace('ColdProbeFallback coldProbe;', '''
 uint8_t productClassified[2]={},productCoolRecover[2]={};
 ColdProbeFallback coldProbe;''')
    filters = d[d.index('void Sensor::SetAverageTemperature('):d.index('// 1. Operating system timer')]
    filters = filters.replace('Sensor::','')
    limits = c[c.index('constexpr uint16_t kProductFallenLeftBit'):c.index('inline float FilteredSensorT_C')]
    funcs = ''.join(function(c,x+'(') for x in [
        'inline float FilteredSensorT_C','inline float FilteredSensorRise_Cpm',
        'inline bool SensorExcludedByClampAlarm','inline bool DefrostAirThChannelUsable',
        'static void DetectSensorAlarms1s','static uint8_t HandleSensorAlarmsForControl',
        'static Phase SelectPhase','static Limits GetLimits','static Targets GetTargets'])
    schedule = c[c.index('     static uint32_t AirOnlyMinToSec('):c.index('     static void StepExhaustByHumidityError(')]
    step = function(c,'static void ControlStep1s()')
    # Влажность и собственно ШИМ не нужны для проверки решений о фазе и ограничении тепла.
    body = step[step.index('const float fish1_C'):step.index('const float w_sup_avg ')]
    body += step[step.index('float heatScale01 ='):step.index('// Регулирование температуры (общая')]
    return (pre+tq+'\n'+ADAPTER+'namespace Sensor {\n'+filters+'\n}\n'+limits+funcs+schedule+
            'void decide(){\n'+body+'\nheatScale=heatScale01; s_lastPhase=(uint8_t)phase;}\n'+DRIVER)

def replay(path):
    """Интерполируем сырые данные между записями Excel, сохраняя разрешение датчика 0,1 °C."""
    import openpyxl
    book = openpyxl.load_workbook(path,read_only=True,data_only=True)
    params = {r[0]:r[2] for r in book['Параметры общие'].values}
    assert [params[k] for k in ('airOnlyPhaseWarmUp_min','airOnlyPhasePlateau_min','maxRuntime_min',
                                'fishColdTarget_C','debugDisableTargetTStop')] == [60,360,480,7,0]
    assert [r[2:] for r in list(book['Параметры по фазам'].values)[1:6]] == [
        (16,18,18),(1,2,.6),(20,24,15),(22,24,20),(24,26,22)]
    last = None
    for row in book.worksheets[0].iter_rows(min_row=2,values_only=True):
        now = row[1]
        if row[66]!=1:
            break
        if now is None:
            continue
        vals = [round(row[i]*10) for i in (5,9,13,17,21)]
        assert all(row[i]==1 for i in (4,8,12,16,20))
        if last is not None:
            n = now-last
            assert 0<n<=60, (now,last)
            for i in range(1,n):
                yield [round(a+(b-a)*i/n) for a,b in zip(old,vals)]+[3]
        yield vals+[3]
        old,last = vals,now
    book.close()


def profile(case):
    """Задаём температуры независимо от выходов, чтобы сравнить одинаковые циклы при разных отказах."""
    for t in range(33001):
        air = min(210,40+t//20)
        hot = min(110,-120+t//60)
        cold = -150+t//110
        mask = 3
        if case=='late':
            cold = -150+t//145
        if case=='slow' and t>=16060:
            cold = min(air,-4+(t-16060)//4)
        if case=='rate' and t>=16200:
            hot = min(150,110+(t-16200)//2)
        if case in ('protect','offline') and t>=16200:
            hot = min(177,110+(t-16200)//10) if t<17400 else 180
        if case.startswith('cross') and t>=24231+int(case[5:] or '-2'):
            hot = air
        # Маска воспроизводит результат проверки связи драйвером, а не физический обмен.
        if case=='fast' and t>=16060:
            cold = min(air,-5+20*(t-16059))
        if case in ('nohot','hotback') and t>=16060:
            if case=='nohot' or t<16600:
                hot = air
            if t>=16200:
                cold = min(40,-3+(t-16200)//2) if t<17100 else 40+(t-17100)//2
        if case=='linkback' and 16060<=t<16130:
            mask = 1
        if case=='offline' and t>=16060:
            mask = 1
        if case=='hot' and t>=16060 or case=='both' and t>=16060 or case=='second' and t>=17000:
            hot = air
        start = {'early':1200,'finish':20000,'late':29000}.get(case,16060)
        if case in ('early','finish','late','cold','mirror','both','second','rate','protect','return','spike'):
            if start<=t<{'return':17000,'spike':start+2}.get(case,99999):
                cold = air
        if case=='mirror':
            hot,cold = cold,hot
        yield [air,air,air,hot,cold,mask]


def main():
    """Компилируем стенд и проверяем время останова и состояния защиты в отдельных процессах."""
    with tempfile.TemporaryDirectory() as folder:
        cpp = Path(folder)/'probe.cpp'
        exe = Path(folder)/'probe.exe'
        cpp.write_text(build(),encoding='utf8')
        args = (['cl','/nologo','/utf-8','/EHsc','/std:c++14','/I'+str(SRC),str(cpp),'/Fe:'+str(exe)]
                if shutil.which('cl') else ['g++','-std=c++14','-I'+str(SRC),str(cpp),'-o',str(exe)])
        subprocess.run(args,cwd=folder,check=True,stdout=sys.stderr)
        print('Сценарий;Секунды;Фаза;По воздуху;Рабочие щупы;Выпадение;Фиксация воздуха;Т слева;Т справа;Коэффициент нагрева;Останов')
        for case in ['normal','cold','mirror','hot','both','second','early','finish','late',
                     'rate','return','protect','spike','slow','cross','offline','fast','nohot','hotback','linkback',*sys.argv[1:]]:
            rows = replay(case) if case.endswith('.xlsx') else profile(case)
            data = ''.join(' '.join(map(str,row))+'\n' for row in rows)
            output = subprocess.run([exe],input=data,text=True,capture_output=True,check=True).stdout
            events = [line.split() for line in output.splitlines()]
            # Не закрепляем ошибочные реакции как эталон. Проверяем штатные и подтверждённые отказы.
            if case in ('normal','hot','spike'):
                assert events[-1][0]=='24231' and events[-1][-1]=='1'
            if case in ('cold','mirror','early','finish','both','second','return','rate','protect','late','offline','fast','linkback'):
                assert events[-1][0]==('29004' if case=='late' else '28800')
                assert events[-1][5]=='1' and events[-1][-1]=='1'
            if case in ('protect','offline'):
                assert {r[0]:r[8] for r in events if r[0] in ('17160','17760')}=={'17160':'0.5000','17760':'0.0000'}
            if case=='rate':
                assert any(r[0]=='16260' and .66<float(r[8])<.68 for r in events)
            if case in ('nohot','hotback'):
                assert any(r[0]=='16260' and r[3]=='2' and r[8]=='1.0000' for r in events)
                assert events[-1][-1]=='1'
                if case=='hotback':
                    assert any(r[0]=='17160' and r[3]=='3' and float(r[8])<.3 for r in events)
            if case=='slow':
                assert all(r[4]=='0' for r in events)
                assert any(r[0]=='16260' and .39<float(r[8])<.41 for r in events)
            if case=='linkback':
                assert any(r[0]=='17160' and r[3]=='3' and r[5]=='1' for r in events)
            for event in events:
                print(';'.join([Path(case).name,*event]))
        # Проверяем каждый сдвиг начала выпадения относительно достижения цели.
        missed = []
        for offset in range(-10,11):
            data = ''.join(' '.join(map(str,row))+'\n' for row in profile('cross'+str(offset)))
            result = subprocess.run([exe],input=data,text=True,capture_output=True,check=True)
            last = result.stdout.splitlines()[-1].split()
            print(';'.join(['cross%+d'%offset,*last]))
            if last[-1]!='1' or not 24231<=int(last[0])<=24235 or last[2]!='0' or float(last[7])<7:
                missed.append(offset)
        print('Пропуски останова при смещениях, с',missed,file=sys.stderr)
        assert not missed


if __name__=='__main__':
    main()
