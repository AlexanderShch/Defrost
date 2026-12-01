"""Проверка рабочей цепочки UART4 с управляемым моментом прихода второго кадра."""
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1] / "STM32CubeIDE/ProjectCode"
source = (root / "CommandReceiver.cpp").read_text(encoding="utf-8-sig")
header = (root / "CommandReceiver.hpp").read_text(encoding="utf-8-sig")


def section(start, end):
    """Берём реализации из прошивки, чтобы проверка следовала за изменениями приёмника."""
    return source[source.index(start):source.index(end, source.index(start))]


code = r"""
#include <cstdint>
#include <cstring>
#include <cassert>
#include <deque>
#include <vector>
#include <cstdio>
using Bytes = std::vector<uint8_t>;
using BaseType_t = int;
using StaticQueue_t = int;
using QueueHandle_t = void*;
constexpr int pdPASS=1, pdFALSE=0, portMAX_DELAY=-1;
#define portYIELD_FROM_ISR(x) ((void)(x))
""" + header[header.index("#define CMD_HEADER_SIZE"):header.index("// Глобальные функции")] + section(
    "struct CommandRxBlock", "static uint8_t TX_Response_Buffer") + r"""
static std::deque<CommandRxBlock> fifo;
static unsigned ackCount, responses, scenario, receiveCalls;
static Bytes ack, request;
static bool s_requestTagged, s_stateTagged=true, s_stateAwaitingAck, s_stateNeedsLog=true;
static uint64_t s_requestId, s_stateRequestId=42;
static uint32_t s_stateRequestedAt, TimeFromStart;
static uint8_t s_stateLog[113], g_commandReceiverHandling, g_currentCmdSkipAudit, g_currentCmdType,
 g_currentCmdCode, g_lastCmdType, g_lastCmdCode, g_lastCmdAckSent, g_lastCmdStatus,
 s_progControlAckSentInHandler, s_resetPendingAfterHandler;
static uint16_t g_lastCmdDeviceTimeSec;
static struct {unsigned totalCommandsReceived,invalidCommands,crcErrors;} commandStats;
int* ServerResponseReceived_SemHandle=&rxQueueControl;
static unsigned fakeTick;
unsigned osKernelGetTickCount(){return fakeTick;}
unsigned osKernelGetTickFreq(){return 1000;}
void ResendLastTelemetry(){assert(false);}
void WaitForResetAckTransmission(unsigned){assert(false);}
void WaitForUart4TxLineIdle(unsigned){assert(false);}
void osDelay(unsigned){assert(false);}
void HAL_NVIC_SystemReset(){assert(false);}
uint16_t MB_GetCRC(volatile uint8_t* p,unsigned n){
 uint16_t c=0xffff;while(n--){c^=*p++;for(int i=0;i<8;i++)c=(c>>1)^((c&1)?0xa001:0);}return c;
}
void CommandReceiver_OnDataReceived(uint16_t);
void inject(const Bytes& b){
 memcpy(dmaBlock.bytes,b.data(),b.size());CommandReceiver_OnDataReceived((uint16_t)b.size());
}
// Перезапущенный DMA немедленно затирает старые байты. Очередь должна владеть копией.
void CommandReceiver_RestartReception(){memset(dmaBlock.bytes,0xa5,sizeof(dmaBlock.bytes));}
int xQueueSendFromISR(QueueHandle_t,const CommandRxBlock* p,int*){
 if(fifo.size()==rxDepth)return 0;fifo.push_back(*p);return pdPASS;
}
void osSemaphoreRelease(int*){
 assert(!s_stateAwaitingAck);++ackCount;
 if(scenario==2)inject(request); // Второй IRQ внутри обработки DATA_OK.
}
void CommandReceiver_SendResponse(CommandResponse_t* r){
 assert(ackCount==1 && responses==0 && s_requestId==43 && s_requestTagged);
 assert(r->status==CMD_STATUS_OK && r->dataLength==113 && !memcmp(r->data,s_stateLog,113));
 ++responses;
}
""" + section("CommandStatus_t CommandReceiver_HandleTelemetry(Command_t *cmd)", "/*\n * Функция: CommandReceiver_HandleProgControl") + r"""
CommandStatus_t CommandReceiver_ProcessCommand(Command_t* cmd){
 if(cmd->commandType==CMD_TYPE_TELEMETRY)return CommandReceiver_HandleTelemetry(cmd);
 assert(cmd->commandType==CMD_TYPE_REQUEST);
 CommandResponse_t response{};
 switch(cmd->commandCode){
""" + section("        case REQ_CMD_GET_PROCESS_LOG:", "        case REQ_CMD_GET_ALARM_FLAGS:") + r"""
 default:assert(false);
 }
 return CMD_STATUS_OK;
}
struct End{};
void CommandReceiver_Init(){
 rxQueue=&fifo;s_stateAwaitingAck=true;
 if(scenario==3){Bytes both=ack;both.insert(both.end(),request.begin(),request.end());inject(both);}
 else {inject(ack);if(scenario==1)inject(request);}
}
int xQueueReceive(QueueHandle_t,CommandRxBlock* out,int){
 ++receiveCalls;if(fifo.empty())throw End{};*out=fifo.front();fifo.pop_front();return pdPASS;
}
""" + section("static bool ProcessCommandFrame", "uint8_t CommandReceiver_IsHandling") + section(
    "void CommandReceiver_OnDataReceived(uint16_t receivedSize)", "/*\n * Обертка") + r"""
Bytes makeFrame(uint8_t type,uint8_t op,uint64_t id,bool parent){
 Bytes b{uint8_t(type|0x80),op,uint8_t(parent?16:8)};
 for(unsigned i=0;i<8;++i)b.push_back(uint8_t(id>>(8*i)));
 if(parent)for(unsigned i=0;i<8;++i)b.push_back(uint8_t(s_stateRequestId>>(8*i)));
 uint16_t crc=MB_GetCRC(b.data(),b.size());b.push_back(uint8_t(crc));b.push_back(uint8_t(crc>>8));return b;
}
int main(){
 ack=makeFrame(0,1,42,false);request=makeFrame(3,15,43,true);
 for(unsigned i=0;i<sizeof(s_stateLog);++i)s_stateLog[i]=uint8_t(i);
 for(scenario=1;scenario<=3;++scenario){
  ackCount=responses=receiveCalls=0;
  try{CommandReceiver_Task(nullptr);}catch(const End&){}
  assert(ackCount==1 && responses==1 && fifo.empty() && receiveCalls==(scenario==3?2u:3u));
  printf("PASS scenario %u: one ACK and one correlated 113-byte response\n",scenario);
 }
 // Каждый возможный разрыв, включая заголовок, requestId и CRC.
 scenario=0;
 for(size_t split=1;split<request.size();++split){
  ackCount=responses=0;s_stateAwaitingAck=true;
  inject(ack);inject(Bytes(request.begin(),request.begin()+split));
  inject(Bytes(request.begin()+split,request.end()));
  while(!fifo.empty()){auto b=fifo.front();fifo.pop_front();ProcessCommandBlock(b);}
  assert(ackCount==1 && responses==1 && commandAssemblySize==0);
 }
 puts("PASS all 20 GET_PROCESS_LOG split positions");
 // Самая сильная фрагментация: отдельное завершение DMA на каждый байт.
 ackCount=responses=0;s_stateAwaitingAck=true;
 Bytes both=ack;both.insert(both.end(),request.begin(),request.end());
 for(auto byte:both){inject(Bytes{byte});auto b=fifo.front();fifo.pop_front();ProcessCommandBlock(b);}
 assert(ackCount==1 && responses==1 && commandAssemblySize==0);
 puts("PASS byte-by-byte DATA_OK and GET_PROCESS_LOG");
 // Старый хвост после тайм-аута или пропуска очереди не должен поглотить новую команду.
 for(unsigned reason=0;reason<2;++reason){
  ackCount=responses=0;s_stateAwaitingAck=true;
  inject(Bytes(request.begin(),request.begin()+3));
  auto b=fifo.front();fifo.pop_front();ProcessCommandBlock(b);
  if(reason==0)fakeTick+=100;else ++rxSequence;
  inject(both);b=fifo.front();fifo.pop_front();ProcessCommandBlock(b);
  assert(ackCount==1 && responses==1 && commandAssemblySize==0);
 }
 puts("PASS stale fragment discarded after 100 ms or a missing block");
}
"""
with tempfile.TemporaryDirectory() as work:
    cpp = Path(work) / "check.cpp"
    cpp.write_text(code, encoding="utf-8")
    subprocess.run(["cl", "/nologo", "/EHsc", "/utf-8", str(cpp), "/Fe:check.exe"], cwd=work, check=True)
    subprocess.run([str(Path(work) / "check.exe")], cwd=work, check=True)
