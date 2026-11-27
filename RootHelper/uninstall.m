#import "uninstall.h"
#import "sign.h"
#import "uicache.h"
#import <TSUtil.h>
#include <errno.h>
#include <notify.h>
#include <unistd.h>

extern void cleanRestrictions(void);
extern NSString *appPathForAppId(NSString *appId);

static BOOL tsRemoveItemIfPresent(NSFileManager *fm, NSURL *url, NSError **errorOut)
{
	if (!url) return YES;

	NSError *err = nil;
	if ([fm removeItemAtURL:url error:&err]) {
		return YES;
	}

	if ([err.domain isEqualToString:NSCocoaErrorDomain] && err.code == NSFileNoSuchFileError) {
		return YES;
	}
	if ([err.domain isEqualToString:NSPOSIXErrorDomain] && err.code == ENOENT) {
		return YES;
	}

	NSLog(@"[uninstallApp] failed to remove %@: %@", url, err);
	if (errorOut && !*errorOut) {
		*errorOut = err;
	}
	return NO;
}

static NSDictionary<NSString *, NSURL *> *tsPluginGroupContainers(LSPlugInKitProxy *pluginProxy)
{
	if (!pluginProxy || ![pluginProxy respondsToSelector:@selector(groupContainerURLs)]) {
		return nil;
	}
	NSDictionary *groups = pluginProxy.groupContainerURLs;
	return [groups isKindOfClass:[NSDictionary class]] ? groups : nil;
}

NSArray<LSApplicationProxy *> *applicationsWithGroupId(NSString *groupId)
{
	LSEnumerator *enumerator = [LSEnumerator enumeratorForApplicationProxiesWithOptions:0];
	NSMutableArray<LSApplicationProxy *> *matches = [NSMutableArray new];
	LSApplicationProxy *proxy = nil;
	while ((proxy = [enumerator nextObject])) {
		if (proxy.groupContainerURLs[groupId] != nil) {
			[matches addObject:proxy];
			continue;
		}
		for (LSPlugInKitProxy *pluginProxy in proxy.plugInKitPlugins) {
			NSDictionary<NSString *, NSURL *> *pluginGroups = tsPluginGroupContainers(pluginProxy);
			if (pluginGroups[groupId] != nil) {
				[matches addObject:proxy];
				break;
			}
		}
	}
	return matches.copy;
}

static BOOL hasOtherOwnersForGroupId(NSString *groupId, NSString *excludingAppId)
{
	LSEnumerator *enumerator = [LSEnumerator enumeratorForApplicationProxiesWithOptions:0];
	LSApplicationProxy *proxy = nil;
	while ((proxy = [enumerator nextObject])) {
		if (excludingAppId && [proxy.bundleIdentifier isEqualToString:excludingAppId]) {
			continue;
		}
		if (proxy.groupContainerURLs[groupId] != nil) {
			return YES;
		}
		for (LSPlugInKitProxy *pluginProxy in proxy.plugInKitPlugins) {
			NSDictionary<NSString *, NSURL *> *pluginGroups = tsPluginGroupContainers(pluginProxy);
			if (pluginGroups[groupId] != nil) {
				return YES;
			}
		}
	}
	return NO;
}

static BOOL tsShouldDeleteGroupId(NSString *groupId, NSString *appId)
{
	if (!groupId.length || [groupId hasPrefix:@"systemgroup."]) {
		return NO;
	}
	return !hasOtherOwnersForGroupId(groupId, appId);
}

int uninstallApp(NSString *appPath, NSString *appId, BOOL useCustomMethod)
{
	NSFileManager *fm = [NSFileManager defaultManager];
	__block NSError *rmErr = nil;

	if (!appId && appPath) {
		// Special case: missing Info.plist; unregister first while path is visible, then delete bundle dir.
		LSApplicationProxy *bundleProxy = [LSApplicationProxy applicationProxyForBundleURL:[NSURL fileURLWithPath:appPath]];
		BOOL unregistered = registerPath(appPath, YES, YES);
		if (!unregistered && bundleProxy.installed) {
			NSLog(@"[uninstallApp] failed to unregister %@", appPath);
			return 1;
		}
		NSURL *bundleContainerURL = [NSURL fileURLWithPath:[appPath stringByDeletingLastPathComponent]];
		if (!tsRemoveItemIfPresent(fm, bundleContainerURL, &rmErr)) {
			return 1;
		}
		cleanRestrictions();
		notify_post("com.apple.LaunchServices.ApplicationsChanged");
		notify_post("com.annibale.var_save");
		sync();
		return 0;
	}

	if (!appId) {
		return 1;
	}

	// Capture container locations before LaunchServices removes the application record.
	LSApplicationProxy *appProxy = [LSApplicationProxy applicationProxyForIdentifier:appId];
	NSString *resolvedAppPath = appPath ?: appProxy.bundleURL.path;
	NSURL *dataContainerURL = appProxy.dataContainerURL;

	NSMutableArray<NSURL *> *pluginContainerURLs = [NSMutableArray new];
	NSMutableDictionary<NSString *, NSURL *> *groupContainers = [NSMutableDictionary new];
	if ([appProxy.groupContainerURLs isKindOfClass:[NSDictionary class]]) {
		[groupContainers addEntriesFromDictionary:appProxy.groupContainerURLs];
	}
	for (LSPlugInKitProxy *pluginProxy in appProxy.plugInKitPlugins) {
		if (pluginProxy.dataContainerURL) {
			[pluginContainerURLs addObject:pluginProxy.dataContainerURL];
		}
		NSDictionary<NSString *, NSURL *> *pluginGroups = tsPluginGroupContainers(pluginProxy);
		if (pluginGroups) {
			[groupContainers addEntriesFromDictionary:pluginGroups];
		}
	}

	BOOL systemMethodSuccessful = NO;
	if (!useCustomMethod) {
		systemMethodSuccessful = [[LSApplicationWorkspace defaultWorkspace] uninstallApplication:appId withOptions:nil];
	}

	BOOL appUninstalled = systemMethodSuccessful;
	if (!systemMethodSuccessful) {
		if (!resolvedAppPath) {
			NSLog(@"[uninstallApp] missing bundle path for %@ after system uninstall failure", appId);
			return 1;
		}
		BOOL wasInstalled = appProxy.installed;
		BOOL unregistered = registerPath(resolvedAppPath, YES, YES);
		if (!unregistered && (wasInstalled || [LSApplicationProxy applicationProxyForIdentifier:appId].installed)) {
			NSLog(@"[uninstallApp] failed to unregister %@", resolvedAppPath);
			return 1;
		}
		NSURL *bundleContainerURL = [NSURL fileURLWithPath:[resolvedAppPath stringByDeletingLastPathComponent]];
		appUninstalled = tsRemoveItemIfPresent(fm, bundleContainerURL, &rmErr);
	}

	if (!appUninstalled) {
		return 1;
	}

	BOOL containerCleanupOk = YES;
	if (dataContainerURL && !tsRemoveItemIfPresent(fm, dataContainerURL, &rmErr)) {
		containerCleanupOk = NO;
	}

	for (NSURL *pluginURL in pluginContainerURLs) {
		if (!tsRemoveItemIfPresent(fm, pluginURL, &rmErr)) {
			containerCleanupOk = NO;
		}
	}

	[groupContainers enumerateKeysAndObjectsUsingBlock:^(NSString *groupId, NSURL *groupURL, BOOL *stop) {
		(void)stop;
		if (!tsShouldDeleteGroupId(groupId, appId)) {
			NSLog(@"[uninstallApp] preserving shared/system group %@ at %@", groupId, groupURL);
			return;
		}
		NSLog(@"[uninstallApp] deleting %@", groupURL);
		(void)tsRemoveItemIfPresent(fm, groupURL, &rmErr);
	}];
	if (rmErr != nil) {
		containerCleanupOk = NO;
	}

	cleanRestrictions();
	notify_post("com.apple.LaunchServices.ApplicationsChanged");
	notify_post("com.annibale.var_save");
	sync();
	return containerCleanupOk ? 0 : 1;
}

int uninstallAppByPath(NSString *appPath, BOOL useCustomMethod)
{
	if (!appPath) return 1;

	NSString *standardizedAppPath = appPath.stringByStandardizingPath;
	if (![standardizedAppPath hasPrefix:@"/var/containers/Bundle/Application/"] && standardizedAppPath.pathComponents.count == 5) {
		return 1;
	}

	NSString *appId = appIdForAppPath(standardizedAppPath);
	return uninstallApp(appPath, appId, useCustomMethod);
}

int uninstallAppById(NSString *appId, BOOL useCustomMethod)
{
	if (!appId) return 1;
	NSString *appPath = appPathForAppId(appId);
	if (!appPath) return 1;
	return uninstallApp(appPath, appId, useCustomMethod);
}

int uninstallAllApps(BOOL useCustomMethod)
{
	int rc = 0;
	for (NSString *appPath in trollStoreInstalledAppBundlePaths()) {
		if (uninstallAppById(appIdForAppPath(appPath), useCustomMethod) != 0) {
			rc = 1;
		}
	}
	return rc;
}
