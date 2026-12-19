#pragma once
#include <stdint.h>

// Запоминает холодный щуп по достоверным измерениям и фиксирует воздушный режим до нового цикла.
struct ColdProbeFallback
{
    uint8_t coldMask = 0u;
    bool active = false;

    bool paired = false;
    uint8_t previousMask = 0u;
    float previousLeft_C = 0.0f, previousRight_C = 0.0f;

    // Потеря связи уже подтверждена опросом шины. Не ждём второго тайм-аута.
    bool Step(uint8_t usable, uint8_t lost, bool pending, float left_C, float right_C)
    {
        if ((coldMask & lost) != 0u)
            active = true;
        // Не меняем роль при подозрении на выпадение или временном исключении канала фильтром.
        if (!active && !pending && usable != 0u && (coldMask == 0u || (coldMask & usable) != 0u))
        {
            if (usable == 3u)
                paired = true;
            coldMask = usable == 3u ? (left_C <= right_C ? 1u : 2u) : usable;
        }
        return active;
    }

    // После работы с парой оставшийся холодный щуп не заменяет утраченную горячую точку.
    // При старте с единственным щупом сохраняем исходный контроль по его показаниям.
    bool HotAvailable(uint8_t usable) const
    {
        return usable != 0u && (!paired || usable != coldMask);
    }

    // Сравниваем только непрерывно доступные каналы. Во время проверки выпадения
    // сохраняем последнюю достоверную точку до решения о составе рабочих щупов.
    bool TargetReached(uint8_t usable, bool pending, float left_C, float right_C, float target_C)
    {
        previousMask &= usable;
        if (pending)
            return false;
        const bool crossed = ((previousMask & 1u) && previousLeft_C < target_C && left_C >= target_C) ||
                             ((previousMask & 2u) && previousRight_C < target_C && right_C >= target_C);
        previousMask = usable;
        previousLeft_C = left_C;
        previousRight_C = right_C;
        return crossed && !active && (!(usable & 1u) || left_C >= target_C) &&
                                    (!(usable & 2u) || right_C >= target_C);
    }
};
