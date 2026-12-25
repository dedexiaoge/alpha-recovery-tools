# M3 paired RAM storage payload

Based on Kevin2651486613/a7r3-toolkit commit bfe803a4072bb41874832a58dac7932f5c7b53e0. The storage geometry change makes virtual nflasha cover the complete user area from EXT_CSD.SEC_COUNT instead of the mapped SDM2 extent. Boot0/boot1 remain separate areas. Byte capacities at or above4GiB are rejected, never truncated. Pair only with published stage1 SHA256 aade8d1fde6ecb6d931971ec3364590b6ddd0b6e9c8bb6247ff1471d70d96d22. Exact combined build hardware acceptance is recorded separately from the already-tested upstream writer and capacity-read path.
