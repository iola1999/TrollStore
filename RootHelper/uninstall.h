#import <Foundation/Foundation.h>
#import <CoreServices/CoreServices.h>
#import "CoreServices.h"

NSArray<LSApplicationProxy *> *applicationsWithGroupId(NSString *groupId);
int uninstallApp(NSString *appPath, NSString *appId, BOOL useCustomMethod);
int uninstallAppByPath(NSString *appPath, BOOL useCustomMethod);
int uninstallAppById(NSString *appId, BOOL useCustomMethod);
int uninstallAllApps(BOOL useCustomMethod);
