variable "name" { type = string }
variable "cidr" { type = string }
variable "nat_per_az" { type = bool }
variable "zone_suffixes" { type = list(string) }
