# Historical health reports

Local administrators can compare rolling 24-hour, seven-day and 30-day periods with the immediately preceding period of equal length. Reports read the monitor’s retained samples and use the same data for browser display and exports. Older data may have expired before the start of either period.

The historical health score applies the dashboard formula to timestamps with complete CPU, memory and disk readings. Each timestamp starts at 100. ServerByte deducts 10 points for each resource at its currently configured alert limit and up to 30 points in proportion to the completed service checks that failed at that timestamp. A point in the graph is the mean score for its hour or day. An empty bucket has no score. Changing an alert limit can change the historical scores because ServerByte stores readings without their original limits.

The availability table shows each currently configured service. Two consecutive known probe results can establish uptime or downtime between them when the gap is at most 45 seconds or one and a half configured check intervals, whichever is longer. The earlier result supplies that interval’s state. An intervening recorded monitoring cycle without a result for that service breaks continuity, even if the host readings are incomplete. Unobserved time, including time when ServerByte is stopped, remains unknown. Total uptime, downtime and unknown time sum across configured services. Availability divides uptime by known time.

A score or availability comparison needs a value in both periods. Check the scored sample count and unknown service time when comparing windows with different coverage. Recommendations use completed checks and sampled resource limits to identify where to review the existing monitor data.
