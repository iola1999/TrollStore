#pragma once

#if HACKIOS_IPA_OPEN_TIMING
#import <Foundation/Foundation.h>
#include <stdatomic.h>
#include <stdio.h>
#include <sys/sysctl.h>

static inline unsigned int TSNextIPAOpenTimingID(void)
{
	static atomic_uint nextID;
	return atomic_fetch_add_explicit(&nextID, 1, memory_order_relaxed) + 1;
}

static inline void TSLogIPAOpenTiming(unsigned int timingID, const char* phase)
{
	if (!timingID)
		return;

	char line[128];
	int length = snprintf(line, sizeof(line), "IPA open id=%u uptime=%.6f phase=%s",
		timingID, NSProcessInfo.processInfo.systemUptime, phase);
	if (length > 0 && (size_t)length < sizeof(line))
		(void)sysctlbyname("kern.annibale.say", NULL, NULL, line, (size_t)length + 1);
}
#else
#define TSLogIPAOpenTiming(timingID, phase) ((void)0)
#endif
