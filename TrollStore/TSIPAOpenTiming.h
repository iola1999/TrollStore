#pragma once

#if HACKIOS_IPA_OPEN_TIMING
#import <Foundation/Foundation.h>
#include <stdatomic.h>

static inline unsigned int TSNextIPAOpenTimingID(void)
{
	static atomic_uint nextID;
	return atomic_fetch_add_explicit(&nextID, 1, memory_order_relaxed) + 1;
}

static inline void TSLogIPAOpenTiming(unsigned int timingID, const char* phase)
{
	if (timingID)
		NSLog(@"IPA open id=%u uptime=%.6f phase=%s", timingID, NSProcessInfo.processInfo.systemUptime, phase);
}
#else
#define TSLogIPAOpenTiming(timingID, phase) ((void)0)
#endif
